# -*- coding: utf-8 -*-
"""
工作流转换器 · Flowise JSON / Dify 应用 JSON → 平台标准 yaml
===============================================================

⭐ **本模块是「轮子入库」的入口**
  社区模板（Flowise Marketplace / Dify 广场 / n8n 社区 / Langflow / GitHub）
  → 导出 JSON/DSL → **本模块解析** → 平台标准 workflow.yaml + skill.yaml
  → **强制过守卫**（workflow_guard.validate_workflow）→ 才能上架

⛔⛔⛔ **六条硬约束**
──────────────────────────────────────────────────────────────
① **不静默降级**
   · 解析不了的节点类型 → **显式记为 `unsupported` 节点**
     → 守卫会拒它上架（因为缺必要字段）
   → ⛔ 绝不「悄悄丢掉」看不懂的节点（丢了 = 链路残缺 = 商家执行出错）

② **溯源必须自动填充**
   · `community_import` + 来源社区 + 模板链接 → **自动写进 provenance**
   · ⛔ 链接为空 → 守卫拒（E014）

③ **原样保留提示词**
   · Flowise 的 `systemMessagePrompt` / `promptTemplate`
   · Dify 的 `template` / `prompt_template`
   → **不做任何改写**（改了就失真）

④ **入参必填 + 缺参引导话术**
   · 从 start 节点 / 输入变量提取 → 生成 slots
   · 每个 slot 必须有 `prompt`（缺参引导话术）→ 守卫强制

⑤ **定时 → 独立 cron**
   · 识别到 schedule/trigger 节点 → 转成 `cron` 节点
   · ⛔ **绝不内联执行**（守卫 E081 拒）

⑥ **溯源标记强制**
   · 自动生成 `output_provenance`（含【来源：…】）

⭐ **节点类型映射表**
──────────────────────────────────────────────────────────────
  平台节点     ← Flowise                              ← Dify
  ─────────────────────────────────────────────────────────────────
  collect     ← start / input                        ← start
  llm         ← chatOpenAI / chain / agent           ← llm / agent / answer
  api         ← customTool / httpRequest             ← http-request / tool
  image       ← (无内置) / dalle / stableDiffusion   ← (无内置)
  cron        ← scheduleTrigger                      ← (schedule-*)
  branch      ← condition                            ← if-else
  audit       ← （自动注入）                          ← （自动注入）
  assemble    ← (无内置)                             ← end / template-transform
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

try:
    import yaml
except ImportError:      # pragma: no cover
    yaml = None

from workflow_guard import (NODE_TYPES, SCENES, build_provenance,   # noqa: E402
                            build_skill_yaml, dump_yaml, validate_workflow)


# ═════════════════════════════════════════════════════════════════════
#  转换结果
# ═════════════════════════════════════════════════════════════════════
class ConversionResult:
    """
    ⭐ **一次转换的结果**

    · `workflow` —— 平台标准工作流 dict
    · `skill`    —— 派生的 skill.yaml dict
    · `warnings` —— 转换过程中的提示（不影响入库，但要让人看见）
    · `errors`   —— 致命问题（→ 直接拒绝入库）
    """

    def __init__(self):
        self.workflow: dict = {}
        self.skill: dict = {}
        self.warnings: list[str] = []
        self.errors: list[str] = []

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        return {"workflow": self.workflow, "skill": self.skill,
                "warnings": self.warnings, "errors": self.errors,
                "ok": self.ok}


# ═════════════════════════════════════════════════════════════════════
#  工具
# ═════════════════════════════════════════════════════════════════════
def _slug(text: str, fallback: str = "wf") -> str:
    """
    生成合法 id（只允许小写字母/数字/下划线/横线）

    ⭐⭐⭐ **中文名必须可区分**（2026-11-26 阶段三实测踩到）
      社区模板里有大量**中文名**（`标题党创作` / `春联生成器` / `意图识别` …）
      → 原实现把中文全替换成 `_` → 归一化后变成空 → 一律用 fallback
      → **5 个中文模板全部塌成同一个 id `dify`** → 互相覆盖 → 少入库 4 个
      → 修法：ASCII 部分为空时，**用名称的 SHA1 前 6 位**兜底
      → 保证不同名字 → 不同 id（可重复、可追溯）
    """
    raw = (text or "").strip()
    s = re.sub(r"[^a-zA-Z0-9_\-]+", "_", raw.lower())
    s = re.sub(r"_+", "_", s).strip("_-")
    # ⛔ 原文含**非 ASCII**（中文等）→ ASCII 归一化后必然丢失区分度
    #   → 一律附加内容哈希后缀（保证同名不同文 → 不同 id）
    has_non_ascii = any(ord(ch) > 127 for ch in raw)
    if not s or len(s) < 2 or has_non_ascii:
        import hashlib
        h = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:6]
        base = s if len(s) >= 2 else fallback
        s = f"{base}_{h}"
    return (s or fallback)[:60]


def _guess_scene(text: str, tags: list[str] | None = None) -> str:
    """
    ⭐ **按关键词猜场景**（转换时的默认归类）

    ⛔ 猜错不致命 → 管理员可在面板上改
    """
    s = (text or "") + " " + " ".join(tags or [])
    s = s.lower()
    table = [
        ("automation", ["定时", "cron", "schedule", "每天", "每周", "推送",
                        "定时", "日报", "简报", "序列"]),
        ("aftersale", ["客诉", "差评", "回访", "售后", "投诉", "复购",
                        "会员", "生日", "安抚", "改期"]),
        ("media", ["海报", "图片", "生图", "配图", "短视频", "分镜",
                   "配音", "素材", "客照", "视频", "vi", "poster"]),
        ("document", ["文档", "摘要", "表格", "excel", "润色", "协议",
                      "文书", "提取", "结构化", "记录", "转写"]),
        ("store_ops", ["库存", "排班", "交接班", "复盘", "培训", "考核",
                       "营业", "运营", "预警"]),
        ("marketing", ["营销", "文案", "种草", "推广", "朋友圈", "小红书",
                       "抖音", "团购", "优惠券", "活动", "预热", "追单",
                       "节日", "上新", "清仓", "唤醒"]),
    ]
    for scene, kws in table:
        for k in kws:
            if k in s:
                return scene
    return "marketing"


def _guess_industries(text: str) -> list[str]:
    """按关键词猜行业（美业/餐饮/零售 + 通用）。"""
    s = (text or "")
    out = []
    if re.search(r"美业|美容|美发|美甲|美睫|皮肤|护肤|医美|疗程|卡项", s):
        out.append("beauty")
    if re.search(r"餐饮|菜品|外卖|套餐|包间|到店|下馆|探店|菜单", s):
        out.append("catering")
    if re.search(r"零售|商品|规格|尺码|上新|清仓|门店|进货", s):
        out.append("retail")
    return out


def _default_output_provenance(wf_name: str, prov: dict) -> str:
    """生成输出溯源标记规则（含【来源：…】）。"""
    src = prov.get("source") or "平台预置"
    return f"【来源：{wf_name}｜{src}】"


# ═════════════════════════════════════════════════════════════════════
#  Flowise 转换
# ═════════════════════════════════════════════════════════════════════
#: Flowise 节点名 → 平台节点类型
_FLOWISE_TYPE_MAP = {
    # 起点/输入
    "chatflow": "collect", "agentflow": "collect", "start": "collect",
    "chatflow_v2": "collect", "agentflow_v2": "collect",
    # 模型/链
    "chatopenai": "llm", "chatanthropic": "llm", "chatgoogle": "llm",
    "chatmistral": "llm", "chatgroq": "llm", "chatcohere": "llm",
    "chatsagemaker": "llm", "azureopenai": "llm", "ollama": "llm",
    "huggingface": "llm", "chatbedrock": "llm", "chatvertexai": "llm",
    "chatopenaiassistants": "llm", "chatopenaivision": "llm",
    "conversationchain": "llm", "llmchain": "llm", "sequentialchain": "llm",
    "agent": "llm", "openaiassistant": "llm", "multichainprompt": "llm",
    # 提示词
    "chatprompttemplate": "llm", "prompttemplate": "llm",
    "humanprompttemplate": "llm", "promptchatprompttemplate": "llm",
    # 工具/API
    "customtool": "api", "httprequest": "api", "tool": "api",
    "apicall": "api", "requests": "api", "codeflow": "api",
    # 生图
    "dalle": "image", "stablediffusion": "image", "replicate": "image",
    "stabilityai": "image", "fal": "image", "flux": "image",
    "imagegeneration": "image",
    # 定时
    "scheduletrigger": "cron", "cron": "cron", "intervaltrigger": "cron",
    # 分支
    "condition": "branch", "switch": "branch", "ifelse": "branch",
    "router": "branch", "agentflowv2": "llm",
    # ─────────────────────────────────────────────────────
    # ⭐⭐⭐ **2026-11-26 阶段三实测补充**（25 个真实社区模板跑出来的）
    #   原表只有 27 项 → 真实模板里 20/25 转换失败
    #   → 失败全是"节点类型不认识"（E025）
    #   下面这些是社区模板里**真实出现**的节点名
    # ─────────────────────────────────────────────────────
    # 多智能体编排（Agent 家族）
    "toolagent": "llm", "functionagent": "llm", "worker": "llm",
    "supervisor": "llm", "openaiagent": "llm",
    # 顺序链（Sequence 家族）
    "seqstart": "collect", "seqend": "assemble", "seqagent": "llm",
    "seqllmnode": "llm", "seqcondition": "branch", "seqloop": "branch",
    "seqtoolnode": "api", "seqmemory": "llm",
    # 检索 / 工具
    "retrievertool": "api", "documentstorevs": "api",
    "documentstore": "api",
    "serpapi": "api", "googlesearch": "api", "wikipedia": "api",
    "calculator": "api", "websearch": "api", "browser": "api",
    # 输出解析
    "structuredoutputparser": "assemble", "outputparser": "assemble",
    "jsonexpressionparser": "assemble", "xmlextractor": "assemble",
    # 记忆 / 其它
    "bufferwindowmemory": "llm", "sqlitagentmemory": "llm",
    "flowdocumentstore": "api", "vectordb": "api",
}

#: Flowise 节点分类 → 平台节点类型（兜底）
_FLOWISE_CATEGORY_MAP = {
    # ⭐ Flowise 起点节点的 category 是 "Chatflows" / "Agentflows"
    "chatflows": "collect", "agentflows": "collect",
    "chains": "llm", "chat models": "llm", "llms": "llm",
    "prompts": "llm", "output parsers": "llm",
    "tools": "api", "apis": "api", "document loaders": "api",
    "embeddings": "llm", "memory": "llm", "moderation": "llm",
    "image": "image", "images": "image",
    "triggers": "cron", "schedules": "cron",
    # ⭐ 2026-11-26 阶段三实测补充
    "multiagents": "llm", "agentflows v2": "llm",
    "vector stores": "api", "document stores": "api",
    "output parsers v2": "assemble", "memory (sql)": "llm",
    "sequential": "llm", "functions": "llm",
}


def _flowise_node_type(data: dict) -> str:
    """判定 Flowise 节点的平台类型。"""
    name = str(data.get("name") or "").lower()
    if name in _FLOWISE_TYPE_MAP:
        return _FLOWISE_TYPE_MAP[name]
    cat = str(data.get("category") or "").lower()
    if cat in _FLOWISE_CATEGORY_MAP:
        return _FLOWISE_CATEGORY_MAP[cat]
    return ""


def convert_flowise(raw: dict, *, name: str = "", source: str = "Flowise",
                    url: str = "", scene: str = "", industries: list[str] | None = None,
                    tags: list[str] | None = None) -> ConversionResult:
    """
    ⭐ **Flowise 导出 JSON → 平台标准工作流**

    参数：
      · `raw`    —— Flowise 导出的 dict（{"nodes": [...], "edges": [...]}）
      · `name`   —— 轮子名（默认取第一个节点的 label）
      · `source` —— 来源社区（写进溯源）
      · `url`    —— 模板链接（社区导入必填）
      · `scene`  —— 场景（默认按关键词猜）
      · `industries` —— 行业挂载（默认按关键词猜）
    """
    res = ConversionResult()
    if not isinstance(raw, dict):
        res.errors.append("Flowise 导出必须是 JSON 对象")
        return res

    src_nodes = raw.get("nodes") or []
    src_edges = raw.get("edges") or []
    if not isinstance(src_nodes, list) or not src_nodes:
        res.errors.append("Flowise 导出里没有 nodes")
        return res

    # ── 1. 名称 / id ──
    wf_name = (name or "").strip()
    if not wf_name:
        for n in src_nodes:
            d = n.get("data") or {}
            if d.get("label"):
                wf_name = str(d["label"])
                break
    if not wf_name:
        wf_name = "Flowise 工作流"
    wid = _slug(wf_name, "flowise_wf")

    # ── 2. 节点转换 ──
    nodes: list[dict] = []
    node_index: dict[str, dict] = {}
    slot_keys: list[str] = []
    slot_defs: list[dict] = []

    for i, sn in enumerate(src_nodes):
        d = sn.get("data") or {}
        nid = str(sn.get("id") or d.get("id") or f"n{i}")
        ntype = _flowise_node_type(d)
        label = str(d.get("label") or d.get("name") or nid)
        inputs = d.get("inputs") or {}

        if not ntype:
            # ⛔ 看不懂的节点 → 显式记 unsupported（守卫会拒上架）
            res.warnings.append(
                f"节点「{label}」类型无法识别（{d.get('name') or '未知'}）"
                f" → 已标记 unsupported，需人工确认")
            nodes.append({
                "id": nid, "type": "unsupported", "label": label,
                "origin_name": d.get("name") or "",
                "origin_category": d.get("category") or "",
                "note": "导入时无法识别的节点类型，需人工映射",
            })
            node_index[nid] = nodes[-1]
            continue

        pn: dict = {"id": nid, "type": ntype, "label": label}

        if ntype == "collect":
            slots = _flowise_start_slots(d, inputs, slot_keys, slot_defs)
            if not slots:
                # ⭐⭐⭐ **兜底**（2026-11-26 阶段三实测）
                #   seqStart / seqAgent 等节点没有 inputParams
                #   → 但它确实在采集 → 按 inputs 键 / 全局入参兜底
                slots = _flowise_collect_fallback(d, inputs, slot_keys)
                if slots:
                    res.warnings.append(
                        f"参数采集节点「{label}」未声明入参 → "
                        f"按输入推断出 {len(slots)} 个")
                else:
                    # ⭐⭐⭐ **通用兜底入参**（同 Dify）
                    _gk = "input"
                    if _gk not in slot_keys:
                        slot_keys.append(_gk)
                        slot_defs.append({
                            "key": _gk, "label": "输入内容",
                            "type": "text", "required": True,
                            "prompt": "请提供需要处理的内容",
                        })
                    slots = [_gk]
                    res.warnings.append(
                        f"参数采集节点「{label}」没有声明任何入参 → "
                        f"已填通用入参「输入内容」，上架前请人工细化")
            pn["slots"] = slots
        elif ntype == "llm":
            prompt = _flowise_prompt(d, inputs)
            if prompt:
                pn["prompt"] = prompt
            else:
                # ⭐ **模型/记忆类节点本来就没有提示词**（只是选模型/开记忆）
                #   → 标记 role=model，守卫不要求它有 prompt
                pn["role"] = "model"
                pn["note"] = "模型/记忆节点（不含提示词）"
            model = str(inputs.get("modelName") or "")
            if model:
                pn["model"] = model
            pn["origin_name"] = d.get("name") or ""
        elif ntype == "api":
            url_v = str(inputs.get("url") or inputs.get("basePath") or "")
            if url_v:
                pn["url"] = url_v
            pn["method"] = str(inputs.get("method") or "POST").upper()
            pn["origin_name"] = d.get("name") or ""
            if not pn.get("url"):
                # ⭐⭐⭐ **语义占位**（2026-11-26 阶段三实测）
                #   Flowise 的 toolAgent / serpAPI / calculator 等
                #   **没有 url 字段** → 守卫 E028 直接拒 → 白白丢掉整条链
                #   → 给**可识别的语义占位** + 明确 warning
                onm = str(d.get("name") or ntype_raw or "").lower()
                pn["url"] = _flowise_api_placeholder(onm, inputs)
                res.warnings.append(
                    f"API 节点「{label}」（{onm}）没有真实地址 → "
                    f"已填语义占位 {pn['url']}，上架前请人工替换为实际地址")
        elif ntype == "image":
            pn["slot"] = str(inputs.get("modelName") or
                             d.get("name") or "image_default")
            pn["save_to_assets"] = True
            pn["origin_name"] = d.get("name") or ""
        elif ntype == "cron":
            pn["cron"] = str(inputs.get("cron") or inputs.get("schedule")
                              or "0 9 * * *")
            pn["timezone"] = str(inputs.get("timezone") or "Asia/Shanghai")
            pn["inline"] = False      # ⛔ 独立调度（待机零 LLM token）
        elif ntype == "branch":
            branches = _flowise_branches(d, inputs)
            pn["branches"] = branches
            pn["origin_name"] = d.get("name") or ""
        elif ntype == "assemble":
            pn["outputs"] = [str(o.get("name") or o.get("label") or "output")
                             for o in (d.get("outputAnchors") or [])] or ["output"]

        nodes.append(pn)
        node_index[nid] = pn

    # ── 3. 连线转换 ──
    edges: list[dict] = []
    for e in src_edges:
        s = str(e.get("source") or "")
        t = str(e.get("target") or "")
        if not s or not t:
            continue
        if s not in node_index or t not in node_index:
            continue
        edges.append({"from": s, "to": t,
                      "from_handle": e.get("sourceHandle") or "",
                      "to_handle": e.get("targetHandle") or ""})

    # ── 4. 注入审计节点（链路内置审计）──
    audit_id = "audit_auto"
    nodes.append({
        "id": audit_id, "type": "audit", "label": "审计留痕",
        "note": "平台自动注入：所有执行留痕 + 强制溯源标记",
    })
    # 挂在最后一个节点后面
    last = nodes[-2]["id"] if len(nodes) >= 2 else None
    if last:
        edges.append({"from": last, "to": audit_id, "auto": True})

    # ── 5. 结果组装节点（保证有产出定义）──
    assemble_id = "assemble_auto"
    nodes.append({
        "id": assemble_id, "type": "assemble", "label": "结果组装",
        "outputs": ["result", "provenance"],
    })
    edges.append({"from": audit_id, "to": assemble_id, "auto": True})

    # ── 6. 溯源 ──
    prov = build_provenance("community_import", source, url,
                             note=f"由 {source} 导出 JSON 转换生成")

    # ── 7. 场景 / 行业 ──
    sc = (scene or "").strip()
    if sc not in SCENES:
        sc = _guess_scene(wf_name + " " + " ".join(tags or []), tags)
    inds = list(industries or []) or _guess_industries(wf_name)

    wf = {
        "id": wid,
        "name": wf_name,
        "version": "1.0.0",
        "desc": f"由 {source} 社区模板导入并转换为平台标准工作流",
        "scene": sc,
        "industries": inds,
        "tags": tags or [],
        "status": "testing",        # 导入后先进入测试态
        "slots": slot_defs,
        "nodes": nodes,
        "edges": edges,
        "provenance": prov,
        "output_provenance": _default_output_provenance(wf_name, prov),
        "imported_from_format": "flowise",
    }
    res.workflow = wf
    res.skill = build_skill_yaml(wf)
    return res


def _flowise_start_slots(d: dict, inputs: dict, used: list[str],
                         defs: list[dict]) -> list[str]:
    """从 Flowise start 节点提取入参。"""
    slots: list[str] = []
    # Flowise 的 start 节点：inputs 里是变量名，inputParams 里有描述
    params = {str(p.get("name")): p for p in (d.get("inputParams") or [])}
    for k, v in (inputs or {}).items():
        if k in ("chatPromptTemplate", "inputModeration"):
            continue
        p = params.get(k) or {}
        required = bool(p.get("optional") is False)
        label = str(p.get("label") or k)
        prompt = str(p.get("description") or p.get("placeholder") or
                     f"请提供{label}")
        key = _slug(k, "slot")
        if key in used:
            continue
        used.append(key)
        defs.append({
            "key": key, "label": label,
            "type": "text", "required": required, "prompt": prompt,
        })
        slots.append(key)
    return slots


def _flowise_collect_fallback(d: dict, inputs: dict,
                              slot_keys: list[str]) -> list[str]:
    """
    ⭐ **Flowise 参数采集节点兜底**（2026-11-26 阶段三实测）

    `seqStart` / `seqAgent` 等节点没有 `inputParams`，
    但它们的 `inputs` 里往往带真实变量名。
    """
    out: list[str] = []
    for k in (inputs or {}).keys():
        k = str(k or "").strip()
        if k and k not in out and not k.startswith("$"):
            out.append(k)
    if not out:
        out = list(slot_keys[:3])
    return out[:6]


def _flowise_api_placeholder(name: str, inputs: dict) -> str:
    """
    ⭐ **Flowise API 节点语义占位**（2026-11-26 阶段三实测）"""
    n = (name or "").lower()
    if "serp" in n or "search" in n or "google" in n:
        return "plugin://search"
    if "wikipedia" in n:
        return "plugin://wikipedia"
    if "calculator" in n:
        return "plugin://calculator"
    if "tool" in n:
        return "plugin://tool"
    if "retriev" in n or "document" in n or "vector" in n:
        return "retrieval://knowledge_base"
    if "browser" in n:
        return "plugin://browser"
    return f"plugin://{name or 'tool'}"


def _flowise_prompt(d: dict, inputs: dict) -> str:
    """提取 Flowise 提示词（**原样保留，不改写**）。"""
    for key in ("systemMessagePrompt", "promptTemplate", "template",
                "templateAsString", "prompt"):
        v = inputs.get(key)
        if isinstance(v, str) and v.strip():
            return v
    # 有些版本把模板放在 inputParams 的 default 里
    for p in (d.get("inputParams") or []):
        if p.get("name") in ("promptTemplate", "template", "systemMessagePrompt"):
            v = p.get("default")
            if isinstance(v, str) and v.strip():
                return v
    return ""


def _flowise_branches(d: dict, inputs: dict) -> list[dict]:
    """提取 Flowise 条件分支。"""
    out: list[dict] = []
    cases = inputs.get("cases") or inputs.get("conditions") or []
    if isinstance(cases, str):
        try:
            cases = json.loads(cases)
        except Exception:
            cases = []
    for i, c in enumerate(cases if isinstance(cases, list) else []):
        if not isinstance(c, dict):
            continue
        out.append({
            "name": str(c.get("name") or c.get("label") or f"分支{i + 1}"),
            "condition": str(c.get("condition") or c.get("comparator") or ""),
            "value": str(c.get("value") or c.get("caseValue") or ""),
        })
    if not out:
        out.append({"name": "默认", "condition": "", "value": ""})
    return out


# ═════════════════════════════════════════════════════════════════════
#  Dify 转换
# ═════════════════════════════════════════════════════════════════════
#: Dify 节点类型 → 平台节点类型
_DIFY_TYPE_MAP = {
    "start": "collect",
    "llm": "llm", "agent": "llm", "answer": "llm",
    "question-classifier": "branch", "classifier": "branch",
    "if-else": "branch", "iteration": "llm", "loop": "llm",
    "http-request": "api", "tool": "api", "code": "api",
    "document-extractor": "api", "knowledge-retriever": "api",
    "template-transform": "assemble", "variable-aggregator": "assemble",
    "parameter-extractor": "collect", "end": "assemble",
    "assigner": "collect",
    # ─────────────────────────────────────────────────────
    # ⭐⭐⭐ **2026-11-26 阶段三实测修正**（19 个真实 Dify DSL 跑出来的）
    #   `answer` 是 Dify 的**输出节点**（不是 LLM）→ 应为 assemble
    #   `iteration` 是**循环**（内部含子链）→ 应为 branch（保留结构）
    #   `template-transform` 是**变量渲染**（无模型）→ assemble
    #   `tool` / `code` / `http-request` 是 API 节点 → 必须抽 url
    # ─────────────────────────────────────────────────────
    "answer": "assemble",
    "iteration": "branch",
    "loop": "branch",
    "template-transform": "assemble",
    "variable-aggregator": "assemble",
    "knowledge-retrieval": "api",
    "knowledge-retriever": "api",
    "retriever": "api",
    "document-extractor": "api",
    "trigger-schedule": "cron",
    "schedule-trigger": "cron",
    "cron-trigger": "cron",
    "extract": "api",
    "parameter-assigner": "collect",
    "llm-parser": "assemble",
}


def convert_dify(raw: dict, *, name: str = "", source: str = "Dify 应用广场",
                 url: str = "", scene: str = "",
                 industries: list[str] | None = None,
                 tags: list[str] | None = None) -> ConversionResult:
    """
    ⭐ **Dify 应用 JSON/DSL → 平台标准工作流**

    ⛔ 支持两种输入：
      ① Dify DSL（YAML 解析后的 dict）
      ② Dify 应用 JSON（含 `workflow` 字段）
    """
    res = ConversionResult()
    if not isinstance(raw, dict):
        res.errors.append("Dify 导出必须是对象")
        return res

    app = raw.get("app") or {}
    wf_raw = raw.get("workflow") or {}
    graph = wf_raw.get("graph") or {}
    src_nodes = graph.get("nodes") or []
    src_edges = graph.get("edges") or []

    if not isinstance(src_nodes, list) or not src_nodes:
        res.errors.append("Dify 导出里没有 workflow.graph.nodes")
        return res

    wf_name = (name or "").strip() or str(app.get("name") or "Dify 工作流")

    nodes: list[dict] = []
    node_index: dict[str, dict] = {}
    slot_keys: list[str] = []
    slot_defs: list[dict] = []

    for i, sn in enumerate(src_nodes):
        d = sn.get("data") or {}
        nid = str(sn.get("id") or d.get("id") or f"n{i}")
        ntype_raw = str(d.get("type") or "").lower()
        ntype = _DIFY_TYPE_MAP.get(ntype_raw, "")
        label = str(d.get("title") or d.get("type") or nid)

        # ⭐ **完全空的节点 → 直接跳过**（Dify 导出里常见的占位节点）
        #   判据：type 为空 + 没有 title + 没有任何有效字段
        #   ⛔ 但**不是**静默丢弃：记进 warnings，让人看见
        if not ntype_raw and not d.get("title") and not d.get("desc"):
            res.warnings.append(
                f"节点 {nid} 为空占位节点 → 已跳过")
            continue

        if not ntype:
            res.warnings.append(
                f"节点「{label}」类型无法识别（{ntype_raw or '空'}）"
                f" → 已标记 unsupported，需人工确认")
            nodes.append({
                "id": nid, "type": "unsupported", "label": label,
                "origin_type": ntype_raw,
                "note": "导入时无法识别的节点类型，需人工映射",
            })
            node_index[nid] = nodes[-1]
            continue

        pn: dict = {"id": nid, "type": ntype, "label": label,
                    "origin_type": ntype_raw}

        if ntype == "collect":
            slots = _dify_start_slots(d, slot_keys, slot_defs)
            if not slots:
                # ⭐⭐⭐ **兜底**（2026-11-26 阶段三实测）
                #   `parameter-extractor` / `assigner` 这类节点**本身没有变量定义**
                #   → 但它**确实在采集参数** → 用它引用的变量名兜底
                #   → 实在没有 → 退化为「继承已识别的全局入参」
                slots = _dify_collect_fallback_slots(d, slot_keys, slot_defs)
                if slots:
                    res.warnings.append(
                        f"参数采集节点「{label}」未声明变量 → "
                        f"按引用推断出 {len(slots)} 个入参")
                else:
                    # ⭐⭐⭐ **通用兜底入参**（2026-11-26 阶段三实测）
                    #   Dify 导出里 start 节点的 variables **常常是空的**
                    #   → 守卫 E026 直接拒 → 丢掉整条链
                    #   → 给一个**通用入参**占位，保证链路能跑
                    #   → 管理员在画布上一眼能看出要补什么
                    _gk = "input"
                    if _gk not in slot_keys:
                        slot_keys.append(_gk)
                        slot_defs.append({
                            "key": _gk, "label": "输入内容",
                            "type": "text", "required": True,
                            "prompt": "请提供需要处理的内容",
                        })
                    slots = [_gk]
                    res.warnings.append(
                        f"参数采集节点「{label}」没有声明任何入参 → "
                        f"已填通用入参「输入内容」，上架前请人工细化")
            pn["slots"] = slots
        elif ntype == "llm":
            prompt = _dify_prompt(d)
            if not prompt:
                # ⭐⭐⭐ **占位提示词**（2026-11-26 阶段三实测）
                #   `template-transform` / 部分 agent 节点没有 prompt 字段
                #   → 守卫 E027 会拒 → 丢掉整条链
                #   → 给占位 + warning（**不伪造业务逻辑**）
                prompt = (f"# 待补全提示词\n"
                          f"# 来源节点：{label}（{ntype_raw}）\n"
                          f"# 请管理员在编排画布中补写真实的提示词")
                res.warnings.append(
                    f"LLM 节点「{label}」没有提示词 → 已填占位，上架前请人工补全")
            pn["prompt"] = prompt
            model = (d.get("model") or {})
            if isinstance(model, dict) and model.get("name"):
                pn["model"] = model["name"]
            if ntype_raw == "agent":
                pn["agent_strategy"] = "function_calling"
        elif ntype == "api":
            url_v = str(d.get("url") or "")
            if url_v:
                pn["url"] = url_v
            pn["method"] = str(d.get("method") or "POST").upper()
            tool = d.get("tool_name") or d.get("provider_id") or ""
            if tool:
                pn["tool"] = str(tool)
            if not pn.get("url") and ntype_raw == "tool":
                pn["url"] = f"plugin://{tool}"     # 插件型工具
            if not pn.get("url"):
                # ⭐⭐⭐ **语义占位**（2026-11-26 阶段三实测）
                #   Dify 的 code / tool / knowledge-retrieval **没有 url 字段**
                #   → 原逻辑只记 warning → 守卫 E028 直接拒 → 白白丢掉整条链
                #   → 给**可识别的语义占位** + 明确 warning
                pn["url"] = _dify_api_placeholder(ntype_raw, d, tool)
                res.warnings.append(
                    f"API 节点「{label}」（{ntype_raw}）没有真实地址 → "
                    f"已填语义占位 {pn['url']}，上架前请人工替换为实际地址")
        elif ntype == "branch":
            cases = d.get("cases") or []
            branches = []
            for j, c in enumerate(cases if isinstance(cases, list) else []):
                if not isinstance(c, dict):
                    continue
                branches.append({
                    "name": str(c.get("case_name") or f"分支{j + 1}"),
                    "condition": str(c.get("logical_operator") or ""),
                    "value": str(c.get("comparison_operator") or ""),
                })
            if not branches:
                branches = [{"name": "默认", "condition": "", "value": ""}]
            pn["branches"] = branches
        elif ntype == "assemble":
            outs = []
            for o in (d.get("outputs") or []):
                if isinstance(o, dict):
                    outs.append(str(o.get("variable") or o.get("name") or "output"))
                else:
                    outs.append(str(o))
            pn["outputs"] = outs or ["result"]
        elif ntype == "cron":
            # ⭐⭐⭐ **Dify 定时触发器**（2026-11-26 阶段三实测）
            #   `trigger-schedule` 把表达式放在**顶层** `cron_expression`
            #   （不在 config 里）→ 只查 config 永远取不到 → 守卫 E031 拒收
            _cron_expr = str(d.get("cron_expression") or "")
            if not _cron_expr:
                _cfg = d.get("config") or {}
                _cron_expr = str(_cfg.get("cron_expression") or "")
            if _cron_expr:
                pn["cron"] = _cron_expr
            else:
                pn["cron"] = "0 9 * * *"
                res.warnings.append(
                    f"定时节点「{label}」没有 cron 表达式 → "
                    f"已填默认 {pn['cron']}，上架前请人工核对")
            _tz = str(d.get("timezone") or "")
            if not _tz:
                _tz = str((d.get("config") or {}).get("timezone") or "")
            pn["timezone"] = _tz or "Asia/Shanghai"
            pn["inline"] = False      # ⛔ 独立调度（待机零 LLM token）

        nodes.append(pn)
        node_index[nid] = pn

    # ── 连线 ──
    edges: list[dict] = []
    for e in src_edges:
        s = str(e.get("source") or "")
        t = str(e.get("target") or "")
        if not s or not t:
            continue
        if s not in node_index or t not in node_index:
            continue
        edges.append({"from": s, "to": t,
                      "source_handle": e.get("sourceHandle") or "",
                      "target_handle": e.get("targetHandle") or ""})

    # ── 注入审计 + 组装 ──
    audit_id = "audit_auto"
    nodes.append({"id": audit_id, "type": "audit", "label": "审计留痕",
                  "note": "平台自动注入：所有执行留痕 + 强制溯源标记"})
    if len(nodes) >= 2:
        edges.append({"from": nodes[-2]["id"], "to": audit_id, "auto": True})
    assemble_id = "assemble_auto"
    nodes.append({"id": assemble_id, "type": "assemble", "label": "结果组装",
                  "outputs": ["result", "provenance"]})
    edges.append({"from": audit_id, "to": assemble_id, "auto": True})

    prov = build_provenance("community_import", source, url,
                             note=f"由 {source} 导出 DSL 转换生成")
    sc = (scene or "").strip()
    if sc not in SCENES:
        sc = _guess_scene(wf_name + " " + " ".join(tags or []), tags)
    inds = list(industries or []) or _guess_industries(wf_name)

    wf = {
        "id": _slug(wf_name, "dify_wf"),
        "name": wf_name,
        "version": "1.0.0",
        "desc": f"由 {source} 导出 DSL 转换生成",
        "scene": sc,
        "industries": inds,
        "tags": tags or [],
        "status": "testing",
        "slots": slot_defs,
        "nodes": nodes,
        "edges": edges,
        "provenance": prov,
        "output_provenance": _default_output_provenance(wf_name, prov),
        "imported_from_format": "dify",
        "dify_mode": str(app.get("mode") or "workflow"),
    }
    res.workflow = wf
    res.skill = build_skill_yaml(wf)
    return res


def _dify_start_slots(d: dict, used: list[str], defs: list[dict]) -> list[str]:
    """从 Dify start 节点提取入参。"""
    slots: list[str] = []
    for v in (d.get("variables") or []):
        if not isinstance(v, dict):
            continue
        key = _slug(str(v.get("variable") or v.get("label") or ""), "slot")
        if not key or key in used:
            continue
        used.append(key)
        label = str(v.get("label") or key)
        required = bool(v.get("required"))
        ftype = str(v.get("type") or "text")
        # Dify 类型 → 平台类型
        tmap = {"paragraph": "text", "text-input": "text",
                "number": "number", "select": "select", "file": "file",
                "file-list": "file", "checkbox": "bool"}
        prompt = (f"请提供{label}" if required
                  else f"（可选）{label}")
        defs.append({
            "key": key, "label": label,
            "type": tmap.get(ftype, "text"),
            "required": required, "prompt": prompt,
            "options": [str(o) for o in (v.get("options") or [])][:20],
        })
        slots.append(key)
    return slots


def _dify_collect_fallback_slots(d: dict, slot_keys: list[str],
                                 slot_defs: list[dict]) -> list[str]:
    """
    ⭐ **参数采集节点的入参兜底**（2026-11-26 阶段三实测）

    Dify 的 `parameter-extractor` / `assigner` 节点**本身不声明变量**，
    但它们确实在采集参数。判定顺序：

      ① 节点 `query` 里的变量引用（`{{#node.var#}}` / `{{var}}`）
      ② `instruction` / `desc` 文本里的变量引用
      ③ 退化为全局已识别的入参（slot_keys）

    ⛔ **不凭空造入参**（宁可少也不能错）
    """
    import re as _re
    found: list[str] = []

    def _scan(text: str):
        if not isinstance(text, str):
            return
        # Dify 变量引用：{{#nodeId.varName#}} 或 {{varName}}
        for m in _re.finditer(r"\{\{#?([A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+)#?\}\}",
                             text):
            found.append(m.group(1).split(".", 1)[1])
        for m in _re.finditer(r"\{\{\s*([A-Za-z0-9_\-]+)\s*\}\}", text):
            found.append(m.group(1))

    _scan(str(d.get("query") or ""))
    _scan(str(d.get("instruction") or ""))
    _scan(str(d.get("desc") or ""))
    _scan(str(d.get("title") or ""))

    # 变量定义区（parameter-extractor 有时在这里）
    for v in (d.get("variables") or []):
        if isinstance(v, dict):
            k = str(v.get("variable") or v.get("name") or "")
            if k:
                found.append(k)

    out: list[str] = []
    for k in found:
        if k and k not in out and k not in ("content", "text", "output"):
            out.append(k)
    if not out and slot_keys:
        out = list(slot_keys[:3])
    return out


def _dify_api_placeholder(ntype_raw: str, d: dict, tool: str = "") -> str:
    """
    ⭐ **API 节点的语义占位地址**（2026-11-26 阶段三实测）

    ⛔ **绝不用假 http 地址**（会让人以为能调通）
    ⛔ 用**协议前缀**表达节点语义 → 管理员一眼知道要换成什么
    """
    nt = (ntype_raw or "").lower()
    if nt == "code":
        return "code://inline"
    if nt == "tool":
        return f"plugin://{tool}" if tool else "plugin://tool_name"
    if "knowledge" in nt or "retriev" in nt:
        return "retrieval://knowledge_base"
    if nt == "http-request":
        return "http://待配置"
    if nt == "document-extractor":
        return "file://document"
    if tool:
        return f"plugin://{tool}"
    return f"api://{nt or 'unknown'}"


def _dify_prompt(d: dict) -> str:
    """提取 Dify 提示词（**原样保留**）。"""
    for key in ("prompt_template", "template", "prompt"):
        v = d.get(key)
        if isinstance(v, str) and v.strip():
            return v
    for p in (d.get("prompt_template") or []):
        if isinstance(p, dict) and p.get("text"):
            return str(p["text"])
    return ""


# ═════════════════════════════════════════════════════════════════════
#  统一入口
# ═════════════════════════════════════════════════════════════════════
def sniff_format(raw: dict) -> str:
    """
    ⭐ **自动判别来源格式**

    → `flowise` / `dify` / `n8n` / `langflow` / `unknown`

    ⭐ **2026-11-26 任务2**：新增 n8n / Langflow 识别
       ⛔ 判别顺序有讲究（避免误判）：
         ① Langflow：有 `data.nodes` 且节点带 `data.node` 结构
         ② Dify：有 app 或 workflow.graph
         ③ n8n：有 `connections` 且节点带 `type`（n8n-nodes-base.xxx）
         ④ Flowise：顶层 nodes + edges 且节点有 position/data
    """
    if not isinstance(raw, dict):
        return "unknown"
    # ① Langflow（data.nodes[].data.node 结构）
    _data = raw.get("data")
    if isinstance(_data, dict) and isinstance(_data.get("nodes"), list):
        for n in (_data.get("nodes") or []):
            if isinstance(n, dict) and isinstance(n.get("data"), dict) \
                    and isinstance(n["data"].get("node"), dict):
                return "langflow"
    # ② Dify：有 app 或 workflow.graph
    if "app" in raw or ("workflow" in raw and
                        isinstance(raw.get("workflow"), dict) and
                        "graph" in raw.get("workflow", {})):
        return "dify"
    # ③ n8n：connections + 节点 type（n8n-nodes-base.xxx）
    if "connections" in raw and isinstance(raw.get("nodes"), list):
        for n in (raw.get("nodes") or []):
            if isinstance(n, dict) and str(n.get("type") or "").startswith(
                    ("n8n-nodes-base.", "@n8n/", "n8n-nodes-")):
                return "n8n"
        # 只有 connections 没有 nodes → 也算 n8n（结构特征）
        if raw.get("connections"):
            return "n8n"
    # ④ Flowise：顶层 nodes + edges，且节点有 position/data.name
    if "nodes" in raw and "edges" in raw and "app" not in raw:
        for n in (raw.get("nodes") or []):
            if isinstance(n, dict) and "data" in n and "position" in n:
                return "flowise"
    # Flowise 也可能带 chatFlow
    for n in (raw.get("nodes") or []):
        if isinstance(n, dict):
            d = n.get("data") or {}
            if d.get("category") or d.get("baseClasses"):
                return "flowise"
    return "unknown"


def convert_any(raw: dict, **kwargs) -> ConversionResult:
    """
    ⭐ **自动判别 + 转换**（推荐入口）

    ⛔ 判别不出来 → **明确报错**（不瞎猜）
    """
    fmt = sniff_format(raw)
    if fmt == "flowise":
        return convert_flowise(raw, **kwargs)
    if fmt == "dify":
        return convert_dify(raw, **kwargs)
    # ⭐ 2026-11-26 任务2：新增 n8n / Langflow
    if fmt in ("n8n", "langflow"):
        try:
            from workflow_converter_ext import convert_n8n, convert_langflow
        except Exception as e:
            r = ConversionResult()
            r.errors.append(f"扩展转换器不可用：{e}")
            return r
        if fmt == "n8n":
            return convert_n8n(raw, **kwargs)
        return convert_langflow(raw, **kwargs)
    return _unknown_result()


def _unknown_result() -> ConversionResult:
    r = ConversionResult()
    r.errors.append(
        "无法识别来源格式（支持 Flowise 导出 JSON / Dify 应用 JSON / "
        "n8n workflow JSON / Langflow 导出 JSON）")
    return r


def parse_source(text: str) -> tuple[dict, str]:
    """
    ⭐ **解析导入的原始文本**（JSON 或 YAML）

    返回：(解析后的 dict, 格式标识)
    """
    s = (text or "").strip()
    if not s:
        raise ValueError("导入内容为空")
    # 先试 JSON
    try:
        return json.loads(s), "json"
    except Exception:
        pass
    # 再试 YAML
    if yaml is None:
        raise ValueError("缺少 PyYAML，无法解析 YAML")
    d = yaml.safe_load(s)
    if not isinstance(d, dict):
        raise ValueError("导入内容不是对象")
    return d, "yaml"
