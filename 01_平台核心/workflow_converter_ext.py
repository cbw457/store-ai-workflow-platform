# -*- coding: utf-8 -*-
"""
工作流转换器扩展 · n8n workflow JSON / Langflow 导出（2026-11-26 任务2）
======================================================================

⭐ **沿用现有转换输出规范**
  · 输出 `workflow.yaml` + `skill.yaml`（同一套结构）
  · 自动追加溯源标记（community_import + 来源 + 链接）
  · 自动注入审计节点 + 结果组装节点
  · ⛔ 看不懂的节点**显式标记 unsupported**（守卫拒它上架，不静默丢弃）
  · ⛔ 缺必填项 → **语义占位 + warning**（不丢弃整条链）

⭐ **本模块是独立新增，不改 convert_flowise / convert_dify**
  → 零回归风险

────────────────────────────────────────────────────────────────────────
n8n 真实导出格式（2026-11-26 实测 · zengfr/n8n-workflow-all-templates）
────────────────────────────────────────────────────────────────────────
```json
{
  "nodes": [
    {"name": "Telegram Trigger",
     "type": "n8n-nodes-base.telegramTrigger",
     "position": [450, 300],
     "parameters": {"updates": ["message"]},
     "typeVersion": 1}
  ],
  "connections": {
    "Telegram Trigger": {"main": [[{"node": "Look for Sticker",
                                    "type": "main", "index": 0}]]}
  },
  "meta": {...}
}
```
⛔ **connections 按「节点名」索引**（不是 id）→ 转换时必须用 name 建映射

────────────────────────────────────────────────────────────────────────
Langflow 真实导出格式（2026-11-26 实测 · Empreiteiro/langflow-templates）
────────────────────────────────────────────────────────────────────────
```json
{
  "name": "Marketing Content Creation",
  "description": "...",
  "data": {
    "nodes": [
      {"id": "Prompt-0l2My",
       "type": "genericNode",
       "position": {"x": 139, "y": 256},
       "data": {"node": {
          "template": {
             "template": {"name": "template", "value": "你是一个…"},
             "code":     {"name": "code", "value": "from langflow…"}
          },
          "base_classes": ["Message"],
          "display_name": "Prompt"}}}
    ],
    "edges": [{"source": "Prompt-0l2My", "target": "Agent-MH2jB"}]
  }
}
```
⛔ **提示词在 `data.node.template.<字段>.value`**（字段是 dict）
⛔ **edges 按节点 id**（source/target）
"""

from __future__ import annotations

import re

from workflow_converter import (ConversionResult, _default_output_provenance,
                                _guess_industries, _guess_scene, _slug,
                                build_provenance)
from workflow_guard import SCENES

# ═════════════════════════════════════════════════════════════════════
#  n8n 节点类型 → 平台 8 类节点
# ═════════════════════════════════════════════════════════════════════
#: ⭐ n8n 节点 type 形如 `n8n-nodes-base.xxx` / `@n8n/n8n-nodes-xxx.xxx`
_N8N_TYPE_MAP = {
    # ── 触发 / 定时 ──
    "scheduletrigger": "cron", "crontrigger": "cron",
    "intervaltrigger": "cron", "timetrigger": "cron",
    "webhook": "collect", "formtrigger": "collect",
    "manualtrigger": "collect", "executeworkflowtrigger": "collect",
    # ── 模型 / LLM ──
    "openai": "llm", "anthropic": "llm", "googleGemini": "llm",
    "ollama": "llm", "azureOpenAi": "llm", "groq": "llm",
    "lmChatOpenAi": "llm", "lmChatAnthropic": "llm",
    "agent": "llm", "chainsawAgent": "llm", "basicAiChain": "llm",
    "openAiAssistant": "llm", "vectorStore": "api",
    # ── 工具 / API ──
    "httpRequest": "api", "code": "api", "function": "api",
    "toolWorkflow": "api", "executeWorkflow": "api",
    "spreadsheet": "api", "googleSheets": "api", "postgres": "api",
    "mySql": "api", "mongoDb": "api", "redis": "api",
    "slack": "api", "telegram": "api", "discord": "api",
    "emailSend": "api", "gmail": "api", "notion": "api",
    "airtable": "api", "supabase": "api", "dropbox": "api",
    "webhookResponse": "api", "crypto": "api",
    "serpApi": "api", "wikipedia": "api", "calculator": "api",
    "duckduckgo": "api", "hubspot": "api", "woocommerce": "api",
    # ── 生图 ──
    "imageGeneration": "image", "dalle": "image",
    "stabilityAi": "image", "fal": "image", "replicate": "image",
    # ── 分支 ──
    "if": "branch", "switch": "branch", "filter": "branch",
    "switchV2": "branch", "merge": "branch",
    # ── 结果 ──
    "noOp": "assemble", "respondToWebhook": "assemble",
    "set": "assemble", "html": "assemble", "markdown": "assemble",
    "editFields": "assemble", "itemLists": "assemble",
    "limit": "assemble", "removeDuplicates": "assemble",
    "splitOut": "assemble", "aggregate": "assemble",
    "dateTime": "assemble", "extractFromFile": "api",
    "readWriteFile": "api", "file": "api",
    # ─────────────────────────────────────────────────────
    # ⭐⭐⭐ **2026-11-26 任务2 实测补充**（10 个真实 n8n 模板跑出来的）
    #   原表 50 项 → 真实模板里的节点大量落空 → 全被标 unsupported
    #   → 守卫直接拒收（E025）→ 白下载
    # ─────────────────────────────────────────────────────
    "readbinaryfile": "api", "readwritefile": "api",
    "extractfromfile": "api", "converttofile": "api",
    "spreadsheetfile": "api", "csv": "api", "xml": "api",
    "html": "api", "rssfeedread": "api",
    "mailgun": "api", "sendgrid": "api", "twilio": "api",
    "s3": "api", "ftp": "api", "ssh": "api",
    "graphql": "api", "jwt": "api", "xml2json": "api",
    "csvtojson": "api", "jsonto csv": "api",
    # 触发器
    "errortrigger": "collect", "emailreadimap": "collect",
    "localfiletrigger": "collect", "rssfeedtrigger": "collect",
    "emailreadimap": "collect",
    # 分支 / 合并
    "merge": "branch", "splitinbatches": "branch",
    "switchv2": "branch", "wait": "branch",
    # 组装
    "converttofile": "assemble", "base64": "assemble",
    "crypto": "api", "compression": "api",
    # 杂项
    "n8ntrigger": "collect", "stopanderror": "assemble",
    "executeWorkflow": "api", "trigger": "collect",
    # ⭐ 触发器统一收口（各种消息平台）
    "telegramtrigger": "collect", "slacktrigger": "collect",
    "discordtrigger": "collect", "emailreadimap": "collect",
    "googletrigger": "collect", "airtabletrigger": "collect",
    "notiontrigger": "collect", "webhooktrigger": "collect",
    "chattrigger": "collect",
    # ─────────────────────────────────────────────────────
    # ⭐⭐⭐ **2026-11-27 阶段三 实测补充**（13593 个真实 n8n 模板抽样统计）
    #   抽样 12 个模板 → 节点类型分布：
    #     stickyNote 54（最高频，纯注释）｜set 27｜code 23｜postgres 19
    #     if 12｜telegram 12｜gmail 9｜dataTable 8｜slack 7
    #     httpRequest 7｜googleSheets 7｜merge 6｜splitOut 5
    #   ⛔ stickyNote 不在表里 → 全被标 unsupported → 守卫 E025 拒收
    #   → 抽到下面这些真实出现过的类型
    # ─────────────────────────────────────────────────────
    # langchain 子包（@n8n/n8n-nodes-langchain.xxx）
    "chainllm": "llm", "chataagent": "llm", "openai": "llm",
    "lmchatanthropic": "llm", "lmchatgoogle": "llm",
    "lmchatollama": "llm", "lmchatgroq": "llm",
    "lmchatmistral": "llm", "lmchatsagemaker": "llm",
    "lmchatazureopenai": "llm", "lmchathuggingface": "llm",
    "embeddingsopenai": "api", "embeddingscohere": "api",
    "embeddingsollama": "api", "embeddingsazureopenai": "api",
    "outputparserstructured": "assemble", "outputparserautofixing": "assemble",
    "chainretriever": "llm", "chainllmwithtools": "llm",
    "mcpclient": "api", "mcpclienttool": "api",
    # 数据 / 表格
    "datatable": "api", "googlesheets": "api",
    "appendorupdaterowin": "api", "appendorupdaterowinsheet": "api",
    "getrows": "api", "lookup": "api", "upsert": "api",
    "googledrive": "api", "sheets": "api",
    # 逻辑 / 分支
    "ifv2": "branch", "switchv3": "branch",
    "removeitemduplicatetable": "branch",
    # 杂项
    "executeworkflowtrigger": "collect", "workflowtrigger": "collect",
    "respondtoworkflow": "assemble", "stuck": "branch",
    "renamekeys": "assemble", "itemlists": "assemble",
    "converttofile": "api", "extractfromfile": "api",
    "httpRequest": "api",
}

#: ⭐⭐⭐ **n8n 注释 / 无业务意义节点**（2026-11-27 新增）
#:   → 必须**跳过**（标 unsupported 会让守卫 E025 拒收整个轮子）
#:   ⛔ 但要在 warnings 里说明（不静默丢弃 —— 与 Langflow 同策略）
#:   · stickyNote  —— 画布上的说明文字（**抽样里最高频，54 个**）
#:   · noOp / disabled —— 空操作
_N8N_SKIP_TYPES = (
    "stickynote", "note", "sticky", "comment",
    "noop", "disabled", "removeduplicates2",
)

#: ⭐ **n8n 境外通道节点**（保留为 api，但入库评审会打【待观察】）
#:   → 不在转换阶段丢（可能通过提示词改造变成通用工具）
#:   → 只在二次标签评审时判归属
_N8N_FOREIGN_CHANNELS = (
    "gmail", "slack", "telegram", "discord", "twilio", "mailgun",
    "sendgrid", "notion", "airtable", "hubspot", "woocommerce",
    "klicktipp", "stripe", "clickup", "monday", "shopify",
)

#: ⭐⭐⭐ **n8n 节点类型语义兜底**（2026-11-27 阶段三新增）
#:
#: 🧭 **为什么需要兜底**
#:   n8n 社区节点类型**几乎无穷无尽**（实测抽样就遇到）：
#:     `openai_chat_model` `qdrant_vector_store` `create_freshdesk_ticket`
#:     `remove_from_source_playlist` `fetch_twse_fund_data` `ping_silent_fail`
#:     `mcp_server_trigger` …
#:   → 靠穷举映射表**永远追不上**
#:   → 实测：每个模板平均只剩 **1 个** 未知类型 → **一个卡点拖垮整个轮子**
#:     （守卫 E025 拒收 → 0/8 通过）
#:
#: ⭐ **解法：按语义关键词兜底**
#:   平台只有 8 类节点语义，不需要知道 n8n 的每个具体类型，
#:   只要判断它属于「模型/工具/触发/分支/组装」哪一类。
#:
#: ⛔ **顺序敏感**：先匹配"强信号"（llm/cron/branch），再退到"弱信号"（api/assemble）
#: ⛔ **不是所有未知类型都该收**：明显是存储/中间件的仍标 unsupported
#:    （见 `_N8N_REJECT_HINTS`）—— 宁可少收，不要把技术垃圾塞进商家库
_N8N_SEMANTIC_LLM = (
    "llm", "chain", "agent", "model", "chat", "prompt", "completion",
    "embedding", "embeddings", "openai", "anthropic", "gemini", "ollama",
    "groq", "mistral", "sagemaker", "huggingface", "cohere", "azureopenai",
    "langchain", "vectorstore", "retriever", "rag",
)
_N8N_SEMANTIC_CRON = ("schedule", "cron", "interval", "timer", "trigger")
_N8N_SEMANTIC_BRANCH = ("switch", "if", "filter", "merge", "split", "route")
_N8N_SEMANTIC_API = (
    "http", "request", "webhook", "api", "fetch", "get", "post", "put",
    "patch", "delete", "create", "update", "send", "read", "write",
    "download", "upload", "execute", "call", "query", "search", "connect",
    "slack", "gmail", "email", "telegram", "discord", "sheets", "sql",
    "database", "mongo", "postgres", "redis", "notion", "airtable",
    "hubspot", "stripe", "twilio", "woocommerce", "shopify",
    # ── 2026-11-27 二轮抽样补充 ──
    "tool", "calculator", "perplexity", "youtube", "wikipedia",
    "serpapi", "duckduckgo", "loader", "dataloader", "document",
    "pdf", "csv", "xml", "html", "markdown", "convert", "extract",
    "transcribe", "speech", "screenshot",
    # ── 2026-11-27 三轮抽样补充 ──
    "twelvedata", "reddit", "linkedin", "twitter", "mastodon",
    "microsoftexcel", "googledocs", "googleslides", "onedrive",
    "vlm", "vision", "ocr", "zendesk", "freshdesk", "intercom",
    "mailchimp", "klaviyo", "sendinblue", "braze",
)
_N8N_SEMANTIC_ASSEMBLE = (
    "set", "code", "aggregate", "limit", "sort", "removeduplicates",
    "renamekeys", "itemlist", "html", "markdown", "json", "csv", "xml",
    "base64", "editfields", "extract", "convert", "format", "parse",
    "compare", "converttofile", "outputparser",
    # ── 2026-11-27 二轮抽样补充 ──
    "memory", "buffer", "window", "store", "output", "replace", "switch",
)

#: ⭐ **明确拒绝的技术中间件**（宁可标 unsupported 让守卫拒，也不塞进商家库）
_N8N_REJECT_HINTS = (
    # ⛔⛔⛔ **stickynote 不在这里**（2026-11-27 修 bug）
    #   stickyNote 是**注释节点** → 走 `_N8N_SKIP_TYPES` 跳过该节点即可
    #   ⛔ 误放进拒绝清单 → 含注释的模板被**整体跳过**（实测 21/30 被误杀）
    "vectorstore", "qdrant", "pinecone", "chroma",
    "milvus", "weaviate", "faiss", "pgvector", "supabase", "duckdb",
    "clickhouse", "bigquery", "snowflake", "teradata",
    "database", "datatable", "mysql", "mariadb", "singlestore",
    "cockroachdb", "crate", "elasticsearch", "opensearch",
    "s3", "ftp", "ssh", "sftp", "sftpnode", "smb",
    # ── 2026-11-27 二轮抽样补充 ──
    "aws", "n8ntraining", "trainingdatastore",
    # ── 2026-11-27 三轮抽样补充 ──
    "nocodb", "influxdb", "timescaledb",
    "vectorstoreinmemory", "vectorstoresupabase", "vectorstorepinecone",
    "vectorstoreqdrant", "vectorstorechromadb", "vectorstoremilvus",
    "vectorstoreweaviate", "vectorstorepgvector", "vectorstorefaiss",
    "toolvectorstore", "insertdatatostore", "getmanyrows",
    "odoo", "gotohuman", "requesthumanreview",
    "sqlgetinquiries", "fetchcompaniesfromodoo",
)


def _n8n_semantic_type(base: str) -> str:
    """
    ⭐⭐⭐ **n8n 节点类型语义兜底**（2026-11-27 阶段三新增）

    返回平台 8 类节点类型之一；无法判断时返回 `""`（→ unsupported）。

    🧭 **匹配顺序（强信号优先）**
       ① cron   —— 定时/触发
       ② llm    —— 模型/智能体/向量检索
       ③ branch —— 分支/合并/拆分
       ④ api    —— 调用/读写/发送
       ⑤ assemble —— 数据加工/组装
    """
    b = (base or "").lower()
    if not b:
        return ""
    # ⛔ 技术中间件 → 明确拒绝
    for _r in _N8N_REJECT_HINTS:
        if _r in b:
            return ""
    if any(k in b for k in _N8N_SEMANTIC_CRON):
        return "cron" if ("schedule" in b or "cron" in b
                           or "interval" in b or "timer" in b) else "collect"
    # ⭐ 生图（必须在 api 之前判断 —— 否则 "editimage" 会落到 api）
    for _k in ("imagegeneration", "editimage", "generateimage",
               "texttoimage", "imagetogenerate", "stabilityai", "dalle",
               "flux", "ideogram", "recraft"):
        if _k in b:
            return "image"
    for _k in _N8N_SEMANTIC_LLM:
        if _k in b:
            return "llm"
    for _k in _N8N_SEMANTIC_BRANCH:
        if _k in b:
            return "branch"
    for _k in _N8N_SEMANTIC_API:
        if _k in b:
            return "api"
    for _k in _N8N_SEMANTIC_ASSEMBLE:
        if _k in b:
            return "assemble"
    return ""

#: ⭐ n8n 触发器类型 → 归一化（去掉 `n8n-nodes-base.` 前缀）
def _n8n_base_type(node_type: str) -> str:
    t = str(node_type or "")
    if "/" in t:
        t = t.split("/")[-1]
    if "." in t:
        t = t.split(".")[-1]
    return t.lower()


# ═════════════════════════════════════════════════════════════════════
#  Langflow 组件 → 平台 8 类节点
# ═════════════════════════════════════════════════════════════════════
_LANGFLOW_TYPE_MAP = {
    # ── 输入 / 采集 ──
    "chatinput": "collect", "textinput": "collect",
    "fileinput": "collect", "messagelistinput": "collect",
    "urlcomponent": "api", "webhook": "collect",
    # ── 模型 / 提示词 ──
    "prompt": "llm", "prompttemplate": "llm",
    "agent": "llm", "agentflow": "llm",
    "openaimodel": "llm", "anthropicmodel": "llm",
    "googlegeminimodel": "llm", "ollamamodel": "llm",
    "lmstudio": "llm", "groqmodel": "llm",
    # ── 工具 ──
    "serp": "api", "serpapi": "api", "arxivcomponent": "api",
    "wikipedia": "api", "duckduckgo": "api", "calculator": "api",
    "customcomponent": "api", "tool": "api", "mcp": "api",
    "notion": "api", "googledrive": "api", "milvus": "api",
    "chroma": "api", "pinecone": "api",
    # ── 生图 ──
    "imagegeneration": "image", "stable diffusion": "image",
    "fal": "image", "replicate": "image", "huggingface": "image",
    # ── 分支 ──
    "conditionalrouter": "branch", "router": "branch",
    "ifelse": "branch", "switch": "branch",
    # ── 输出 ──
    "chatoutput": "assemble", "textoutput": "assemble",
    "parsercomponent": "assemble", "dataoutput": "assemble",
    "noteflow": "assemble",
    # ─────────────────────────────────────────────────────
    # ⭐⭐⭐ **2026-11-26 任务2 实测补充**（6 个真实 Langflow 模板跑出来的）
    # ─────────────────────────────────────────────────────
    "parser": "assemble", "typeconvert": "assemble",
    "structuredoutput": "assemble", "chatoutput": "assemble",
    "languagemodel": "llm", "languagemodelcomponent": "llm",
    "openai": "llm", "openaiembeddings": "api",
    "prompttemplate": "llm", "prompttemplatev2": "llm",
    "url": "api", "urlcomponent": "api",
    "readfile": "api", "file": "api",
    "splittext": "api", "splittextcomponent": "api",
    "serpsearchapi": "api", "serpsearch": "api",
    "arxiv": "api", "arxivcomponent": "api",
    "loop": "branch", "loopcomponent": "branch",
    "textinput": "collect", "chatinput": "collect",
    "message": "assemble", "messagelistoutput": "assemble",
    "csvtoexcel": "api", "excel": "api",
}

#: ⭐ **Langflow 注释节点**（Note 只是画布上的说明文字，不参与执行）
#:   → 必须**跳过**（不能标 unsupported → 否则守卫拒收）
#:   ⛔ 但要在 warnings 里说明（不静默丢弃）
_LANGFLOW_SKIP_TYPES = ("note", "noteflow", "sticky", "comment")


def _langflow_base_type(node: dict) -> str:
    """取 Langflow 组件类型（优先 display_name / id 前缀）。"""
    inner = ((node.get("data") or {}).get("node") or {})
    dn = str(inner.get("display_name") or "").strip().lower()
    if dn:
        return dn.replace(" ", "")
    nid = str(node.get("id") or "")
    if "-" in nid:
        return nid.split("-")[0].strip().lower()
    return str(inner.get("name") or "").strip().lower()


# ═════════════════════════════════════════════════════════════════════
#  n8n 转换
# ═════════════════════════════════════════════════════════════════════
def convert_n8n(raw: dict, *, name: str = "", source: str = "n8n 社区",
                url: str = "", scene: str = "",
                industries: list[str] | None = None,
                tags: list[str] | None = None) -> ConversionResult:
    """
    ⭐ **n8n workflow JSON → 平台标准工作流**

    ⛔ **connections 按节点名索引** → 必须用 name 建映射（不是 id）
    ⛔ 看不懂的节点 → `unsupported`（守卫会拒它上架，不静默丢弃）
    """
    res = ConversionResult()
    if not isinstance(raw, dict):
        res.errors.append("n8n 导出必须是 JSON 对象")
        return res

    src_nodes = raw.get("nodes") or []
    src_conn = raw.get("connections") or {}
    if not isinstance(src_nodes, list) or not src_nodes:
        res.errors.append("n8n 导出里没有 nodes")
        return res

    wf_name = (name or "").strip() or str(raw.get("name") or "")
    if not wf_name:
        for n in src_nodes:
            if n.get("name"):
                wf_name = str(n["name"])
                break
    if not wf_name:
        wf_name = "n8n 工作流"
    wid = _slug(wf_name, "n8n_wf")

    nodes: list[dict] = []
    name_to_id: dict[str, str] = {}
    slot_keys: list[str] = []
    slot_defs: list[dict] = []

    for i, sn in enumerate(src_nodes):
        sname = str(sn.get("name") or f"n{i}")
        stype = str(sn.get("type") or "")
        base = _n8n_base_type(stype)
        nid = _slug(sname, f"n{i}")
        # ⛔ 同名节点 → id 必须唯一
        if nid in name_to_id.values():
            nid = f"{nid}_{i}"

        # ⭐⭐⭐ **注释 / 空操作节点 → 跳过**（2026-11-27 阶段三新增）
        #   ⛔ 标 unsupported 会让守卫 E025 拒收**整个轮子**
        #   ⛔ stickyNote 在真实模板里最高频（抽样 12 个模板出现 54 次）
        #   ⛔ 但要在 warnings 里说明（不静默丢弃）
        if base in _N8N_SKIP_TYPES:
            res.warnings.append(
                f"节点「{sname}」（{stype}）是注释/空操作节点 → 已跳过")
            continue

        name_to_id[sname] = nid

        ntype = _N8N_TYPE_MAP.get(base, "")
        params = sn.get("parameters") or {}

        # ⭐⭐⭐ **语义兜底**（2026-11-27 阶段三新增）
        #   映射表没命中 → 按语义关键词判断属于哪一类
        #   ⛔ 仍判不出 → 才标 unsupported（守卫会拒收）
        if not ntype:
            ntype = _n8n_semantic_type(base)
            if ntype:
                res.warnings.append(
                    f"节点「{sname}」（{stype}）按语义归类为 {ntype}")

        # ⭐⭐⭐ **技术中间件一律拒绝**（2026-11-27 三轮抽样修法）
        #   ⛔ 映射表里 `mySql`/`postgres` 等被映射成 api → 走不到拒绝清单
        #   → 必须在**映射表命中之后**再查一次
        #   → 数据库 / 向量库 / 对象存储 → 不是门店业务能力 → 拒收
        for _r in _N8N_REJECT_HINTS:
            if _r in base:
                ntype = ""
                res.warnings.append(
                    f"节点「{sname}」（{stype}）是技术中间件（{_r}）"
                    f"→ 不纳入商家可用轮子")
                break

        if not ntype:
            res.warnings.append(
                f"节点「{sname}」（{stype}）类型无法识别 → "
                f"已标记 unsupported，需人工映射")
            nodes.append({
                "id": nid, "type": "unsupported", "label": sname,
                "origin_type": stype, "origin_name": sname,
                "note": "n8n 节点类型未映射，需人工确认",
            })
            continue

        pn: dict = {"id": nid, "type": ntype, "label": sname,
                    "origin_type": stype, "origin_name": sname}
        if sn.get("typeVersion"):
            pn["type_version"] = sn.get("typeVersion")

        if ntype == "collect":
            # ⭐ 触发器节点 → 参数采集
            keys = _n8n_trigger_slots(base, params)
            for k, lb in keys:
                if k not in slot_keys:
                    slot_keys.append(k)
                    slot_defs.append({
                        "key": k, "label": lb, "type": "text",
                        "required": True, "prompt": f"请提供{lb}"})
            _keys = [k for k, _ in keys]
            if not _keys:
                _keys = ["input"]
            pn["slots"] = _keys
            # ⭐ **顶层 slots 定义必须覆盖节点引用的 key**
            #   ⛔ 2026-11-26 实测踩到：n8n 触发器抽不到入参
            #      → 节点 slots=['input'] 但顶层 slots=[] → 定义与引用不一致
            #      → 运行时缺参话术为空 → 商家不知道要提供什么
            for _k in _keys:
                if _k not in slot_keys:
                    slot_keys.append(_k)
                    _lb = dict(keys).get(_k, "输入内容") if keys else "输入内容"
                    slot_defs.append({"key": _k, "label": _lb,
                                      "type": "text", "required": True,
                                      "prompt": f"请提供{_lb}"})
        elif ntype == "llm":
            prompt = _n8n_prompt(base, params)
            if prompt:
                pn["prompt"] = prompt
            else:
                pn["prompt"] = (
                    f"# 待补全提示词\n"
                    f"# 来源节点：{sname}（{stype}）\n"
                    f"# 请管理员在编排画布中补写真实的提示词")
                res.warnings.append(
                    f"LLM 节点「{sname}」没有可提取的提示词 → "
                    f"已填占位，上架前请人工补全")
            model = (params.get("model") or "")
            if model:
                pn["model"] = str(model)
        elif ntype == "api":
            url_v = str(params.get("url") or params.get("path") or "")
            pn["url"] = url_v or f"n8n://{base}"
            pn["method"] = str(params.get("method") or "POST").upper()
            if not url_v:
                res.warnings.append(
                    f"API 节点「{sname}」没有真实地址 → "
                    f"已填语义占位 {pn['url']}，上架前请人工替换")
        elif ntype == "cron":
            pn["cron"] = str(params.get("cronExpression") or "0 9 * * *")
            pn["timezone"] = str(params.get("timezone") or "Asia/Shanghai")
            pn["inline"] = False        # ⛔ 独立调度（待机零 token）
        elif ntype == "branch":
            pn["branches"] = [{"name": "默认", "condition": "", "value": ""}]
        elif ntype == "image":
            pn["slot"] = str(params.get("model") or "image_default")
            pn["save_to_assets"] = True
        elif ntype == "assemble":
            pn["outputs"] = ["result"]

        nodes.append(pn)

    # ── 连线（connections 按**节点名**索引）──
    edges: list[dict] = []
    for src_name, conn in (src_conn or {}).items():
        if not isinstance(conn, dict):
            continue
        from_id = name_to_id.get(str(src_name))
        if not from_id:
            continue
        for conn_type, groups in (conn or {}).items():
            if not isinstance(groups, list):
                continue
            for grp in groups:
                if not isinstance(grp, list):
                    continue
                for item in grp:
                    if not isinstance(item, dict):
                        continue
                    to_id = name_to_id.get(str(item.get("node") or ""))
                    if not to_id:
                        continue
                    edges.append({"from": from_id, "to": to_id,
                                  "source_handle": str(conn_type)})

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
                             note=f"由 {source} 导出 workflow JSON 转换生成")
    sc = (scene or "").strip()
    if sc not in SCENES:
        sc = _guess_scene(wf_name + " " + " ".join(tags or []), tags)
    inds = list(industries or []) or _guess_industries(wf_name)

    wf = {
        "id": wid,
        "name": wf_name,
        "version": "1.0.0",
        "scene": sc,
        "industries": inds,
        "status": "draft",
        "desc": wf_name,
        "tags": list(tags or []) + ["n8n导入"],
        "slots": slot_defs,
        "nodes": nodes,
        "edges": edges,
        "provenance": prov,
        "output_provenance": _default_output_provenance(wf_name, prov),
    }
    res.workflow = wf
    return res


def _n8n_trigger_slots(base: str, params: dict) -> list[tuple[str, str]]:
    """从 n8n 触发器参数里抽出入参。"""
    out: list[tuple[str, str]] = []
    for k, v in (params or {}).items():
        if isinstance(v, (str, int, float)) and str(v).strip():
            out.append((_slug(k, "param"), str(k)))
    return out[:6]


def _n8n_prompt(base: str, params: dict) -> str:
    """从 n8n 节点参数里抽提示词。"""
    p = params or {}
    for key in ("prompt", "promptValues", "text", "systemPrompt",
                "systemMessage", "instructions", "promptTemplate"):
        v = p.get(key)
        if isinstance(v, str) and v.strip():
            return v
        if isinstance(v, dict):
            # 复杂值 → 递归找字符串
            found = _first_long_string(v)
            if found:
                return found
    return ""


def _first_long_string(obj, min_len: int = 20) -> str:
    """递归找第一个够长的字符串（用于嵌套参数）。"""
    if isinstance(obj, str):
        return obj if len(obj) >= min_len else ""
    if isinstance(obj, dict):
        for v in obj.values():
            s = _first_long_string(v, min_len)
            if s:
                return s
    if isinstance(obj, list):
        for v in obj:
            s = _first_long_string(v, min_len)
            if s:
                return s
    return ""


# ═════════════════════════════════════════════════════════════════════
#  Langflow 转换
# ═════════════════════════════════════════════════════════════════════
def convert_langflow(raw: dict, *, name: str = "", source: str = "Langflow 社区",
                     url: str = "", scene: str = "",
                     industries: list[str] | None = None,
                     tags: list[str] | None = None) -> ConversionResult:
    """
    ⭐ **Langflow 导出 JSON → 平台标准工作流**

    ⛔ 提示词在 `data.node.template.<字段>.value`
    ⛔ edges 按节点 id
    """
    res = ConversionResult()
    if not isinstance(raw, dict):
        res.errors.append("Langflow 导出必须是 JSON 对象")
        return res

    data = raw.get("data") or {}
    src_nodes = data.get("nodes") or []
    src_edges = data.get("edges") or []
    if not isinstance(src_nodes, list) or not src_nodes:
        res.errors.append("Langflow 导出里没有 data.nodes")
        return res

    wf_name = (name or "").strip() or str(raw.get("name") or "")
    if not wf_name:
        wf_name = "Langflow 工作流"
    wid = _slug(wf_name, "langflow_wf")

    nodes: list[dict] = []
    id_set: set[str] = set()
    slot_keys: list[str] = []
    slot_defs: list[dict] = []

    for i, sn in enumerate(src_nodes):
        nid = str(sn.get("id") or f"n{i}")
        if nid in id_set:
            nid = f"{nid}_{i}"
        id_set.add(nid)
        inner = ((sn.get("data") or {}).get("node") or {})
        base = _langflow_base_type(sn)
        label = str(inner.get("display_name") or nid)

        ntype = _LANGFLOW_TYPE_MAP.get(base, "")
        if not ntype and base in _LANGFLOW_SKIP_TYPES:
            # ⭐ **注释节点**（Note）→ 跳过（不参与执行）
            #   ⛔ 不能标 unsupported → 守卫会拒收整个轮子
            #   ⛔ 但要记 warning（不静默丢弃）
            res.warnings.append(
                f"组件「{label}」是注释节点（不参与执行）→ 已跳过")
            continue
        if not ntype:
            res.warnings.append(
                f"组件「{label}」（{base}）类型无法识别 → "
                f"已标记 unsupported，需人工映射")
            nodes.append({
                "id": nid, "type": "unsupported", "label": label,
                "origin_type": base, "origin_name": label,
                "note": "Langflow 组件类型未映射，需人工确认",
            })
            continue

        tmpl = inner.get("template") or {}
        pn: dict = {"id": nid, "type": ntype, "label": label,
                    "origin_type": base, "origin_name": label}

        if ntype == "collect":
            pn["slots"] = ["input"]
            # ⭐ 顶层 slots 定义必须覆盖节点引用的 key
            if "input" not in slot_keys:
                slot_keys.append("input")
                slot_defs.append({"key": "input", "label": "输入内容",
                                  "type": "text", "required": True,
                                  "prompt": "请提供需要处理的内容"})
        elif ntype == "llm":
            prompt = _langflow_prompt(tmpl)
            if prompt:
                pn["prompt"] = prompt
            else:
                pn["prompt"] = (
                    f"# 待补全提示词\n"
                    f"# 来源组件：{label}（{base}）\n"
                    f"# 请管理员在编排画布中补写真实的提示词")
                res.warnings.append(
                    f"LLM 组件「{label}」没有提示词 → "
                    f"已填占位，上架前请人工补全")
        elif ntype == "api":
            url_v = _langflow_url(tmpl)
            pn["url"] = url_v or f"langflow://{base}"
            pn["method"] = "POST"
            if not url_v:
                res.warnings.append(
                    f"API 组件「{label}」没有真实地址 → "
                    f"已填语义占位 {pn['url']}，上架前请人工替换")
        elif ntype == "cron":
            pn["cron"] = "0 9 * * *"
            pn["timezone"] = "Asia/Shanghai"
            pn["inline"] = False
        elif ntype == "branch":
            pn["branches"] = [{"name": "默认", "condition": "", "value": ""}]
        elif ntype == "image":
            pn["slot"] = str(tmpl.get("model") or "image_default")
            pn["save_to_assets"] = True
        elif ntype == "assemble":
            pn["outputs"] = ["result"]

        nodes.append(pn)

    # ── 连线（按 id）──
    edges: list[dict] = []
    for e in src_edges:
        if not isinstance(e, dict):
            continue
        s = str(e.get("source") or "")
        t = str(e.get("target") or "")
        if s in id_set and t in id_set:
            edges.append({"from": s, "to": t,
                          "source_handle": str(e.get("sourceHandle") or "")})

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
                             note=f"由 {source} 导出 JSON 转换生成")
    sc = (scene or "").strip()
    if sc not in SCENES:
        sc = _guess_scene(wf_name + " " + " ".join(tags or []), tags)
    inds = list(industries or []) or _guess_industries(wf_name)

    wf = {
        "id": wid,
        "name": wf_name,
        "version": "1.0.0",
        "scene": sc,
        "industries": inds,
        "status": "draft",
        "desc": str(raw.get("description") or wf_name)[:200],
        "tags": list(tags or []) + ["langflow导入"],
        "slots": slot_defs,
        "nodes": nodes,
        "edges": edges,
        "provenance": prov,
        "output_provenance": _default_output_provenance(wf_name, prov),
    }
    res.workflow = wf
    return res


#: ⭐ Langflow 提示词候选字段（按优先级）
_LANGFLOW_PROMPT_FIELDS = (
    "template", "system_message", "system_prompt", "prompt",
    "text", "instruction", "instructions", "content", "value",
)


def _langflow_prompt(tmpl: dict) -> str:
    """
    ⭐ **从 Langflow template 抽提示词**

    ⛔ 字段值是 dict（`{"name": ..., "value": "..."}`）→ 取 `value`
    """
    tmpl = tmpl or {}
    for key in _LANGFLOW_PROMPT_FIELDS:
        v = tmpl.get(key)
        if isinstance(v, dict):
            val = v.get("value")
            if isinstance(val, str) and val.strip():
                return val
        elif isinstance(v, str) and v.strip() and key != "code":
            return v
    # ⛔ 兜底：找任意长文本字段（跳过 code —— 那是 Python 代码不是提示词）
    for k, v in tmpl.items():
        if k == "code":
            continue
        if isinstance(v, dict):
            val = v.get("value")
            if isinstance(val, str) and len(val.strip()) >= 20:
                return val
    return ""


def _langflow_url(tmpl: dict) -> str:
    """从 Langflow template 抽 URL。"""
    tmpl = tmpl or {}
    for key in ("url", "base_url", "endpoint", "api_url", "host"):
        v = tmpl.get(key)
        if isinstance(v, dict):
            val = v.get("value")
            if isinstance(val, str) and val.strip():
                return val
        elif isinstance(v, str) and v.strip():
            return v
    return ""
