# -*- coding: utf-8 -*-
"""
轮子名称与通用性判定（阶段③）
==================================

⭐ **需求依据（2026-11-27 决策层裁决）**
   「优先寻找：不绑定特定行业、所有门店商家都能复用的通用自动化轮子」
   「禁止直接因为第一眼看到某个行业词，就直接丢进行业包，
     很多轮子改一下提示词就能变成全行业通用工具，不要漏掉」

🧭 **两个问题**
   ① **名字过长** —— n8n 目录名是长英文描述（60~90 字符），
      守卫 E005 要求 name ≤ 60 → 8/10 候选被拒
   ② **通用性判定** —— 目录名里绑定的是「境外 SaaS 集成」还是「业务能力」？
      · 绑定集成（Gmail/LinkedIn/Slack）→ 技术绑定，不是门店能力
      · 业务能力（SEO分析/关键词筛选/回复生成）→ 通用工具

⭐ **核心原则（守住裁决）**
   ❌ 集成绑定 **不等于** 行业绑定
   → Gmail 自动回复 = **公共池**（换个通道就是门店通用能力）
   → 美业术前告知 = **行业包**（业务规则绑定）
   → 所以这里只判「技术集成 vs 业务能力」，**不判行业归属**
"""

from __future__ import annotations

import re

#: ⭐ **境外 SaaS / 技术集成**（目录名里出现 → 技术绑定，不是业务能力）
TECH_INTEGRATIONS = [
    "gmail", "slack", "telegram", "discord", "linkedin", "twitter",
    "facebook", "instagram", "youtube", "tiktok", "reddit",
    "clickup", "notion", "airtable", "hubspot", "salesforce", "zendesk",
    "freshdesk", "intercom", "jira", "confluence", "monday", "trello",
    "asana", "shopify", "woocommerce", "stripe", "paypal", "mailchimp",
    "sendgrid", "twilio", "dropbox", "onedrive", "google-drive",
    "google-sheets", "googlesheets", "sheets", "excel", "airtable",
    "calendar", "google-calendar", "outlook", "teams", "zoom", "calendly",
    "bitwarden", "1password", "lastpass", "datadog", "sentry", "pagerduty",
    "atlassian", "zapier", "make", "n8n", "apify", "phantombuster",
    "scrapfly", "brightdata", "proxycurl",
    "buffer", "later", "hootsuite", "squarespace", "webflow", "wordpress",
    "ghost", "medium", "substack", "beehiiv", "convertkit",
    "pos", "square", "toast", "lightspeed", "shopify-pos",
    "docusign", "adobe", "canva", "figma", "miro", "loom",
    "openai", "anthropic", "gemini", "gpt-", "claude", "llama", "mistral",
    "perplexity", "elevenlabs", "deepseek", "langchain", "pinecone",
    "qdrant", "weaviate", "chroma", "faiss", "mongodb", "postgres",
    "mysql", "redis", "elasticsearch", "kafka", "airbyte", "dbt",
    "docker", "kubernetes", "terraform", "ansible", "jenkins",
    "github", "gitlab", "bitbucket", "grafana", "prometheus",
]

#: ⭐ **「可替换通道」集成**（2026-11-27 修 bug）
#:   这类通道只是**投递方式**，业务能力本身是通用的
#:   → WhatsApp 自动回复 = 门店通用能力（换微信一样能用）
#:   → ⛔ 不能因为出现 whatsapp 就判「仅技术绑定」
#:   ⚠️ 但 facebook / instagram / twitter 属于**海外社媒**
#:      —— 国内商家基本不用 → 仍算技术绑定（但不是"仅"，只要有业务词就算 generic）
REPLACEABLE_CHANNELS = [
    "whatsapp", "line", "wechat", "telegram", "discord", "sms",
    "email", "mail", "twilio", "sendgrid", "mailgun", "mailchimp",
]

#: ⭐ **业务能力关键词**（出现 → 是"门店能力"，不是纯技术绑定）
BUSINESS_CAPABILITIES = [
    "content", "post", "caption", "copy", "blog", "article", "newsletter",
    "email", "reply", "respond", "response", "review", "rating",
    "feedback", "customer", "client", "lead", "prospect", "contact",
    "appointment", "booking", "schedule", "reminder", "follow", "outreach",
    "summary", "summarize", "extract", "extraction", "parse", "analyz",
    "categoriz", "classif", "tag", "keyword", "seo", "sentiment",
    "translate", "translat", "rewrite", "rephrase", "summar", "prompt",
    "faq", "ticket", "support", "invoice", "receipt", "order", "inventory",
    "stock", "quote", "quotation", "estimate", "invoice", "report",
    "chart", "graph", "dashboard", "form", "survey", "poll", "record",
    "tracking", "monitor", "alert", "notify", "notification", "remind",
    "table", "spreadsheet", "csv", "pdf", "document", "file", "image",
    "video", "audio", "voice", "transcri", "ocr", "poster", "banner",
    "generate", "create", "build", "make", "automate", "manage", "organize",
    "track", "convert", "clean", "validate", "enrich", "score", "rank",
    "personaliz", "segment", "target", "campaign", "promo", "discount",
    "gift", "coupon", "loyalty", "membership", "booking", "reservation",
]

#: ⭐ **明显不是门店场景**（整轮排除）
REJECT_SCENARIOS = [
    "crypto", "trading", "blockchain", "nft", "binance", "coinbase",
    "stock-market", "forex", "devops", "cicd", "kubernetes", "terraform",
    "jenkins", "docker", "microservice", "serverless", "graphql-api",
    "postgres", "mongodb", "machine-learning", "fine-tune", "lora",
    "job-apply", "job-application", "resume", "cover-letter", "linkedin-recruiter",
    "candidate", "recruitment", "hiring", "interview", "ats-",
    "healthcare", "patient", "diagnosis", "prescription", "medical-record",
    "insurance-claim", "student", "exam", "quiz-answer", "course-completion",
    "chess", "game", "sports-betting", "poker", "crypto-tax",
    "web3", "solidity", "smart-contract", "terraform-module",
]


def strip_num_prefix(name: str) -> str:
    """去掉 n8n 目录名的数字前缀（`3108-seo-...` → `seo-...`）。"""
    return re.sub(r"^\d+-", "", str(name or ""))


def make_name(raw: str, max_len: int = 58) -> str:
    """
    ⭐ 把长英文目录名压成合法的短名称。

    策略：按 `-` 切词，保留**信息量最高**的前 N 个词
    → 保留原义，不编造
    """
    s = strip_num_prefix(raw).replace("_", "-").strip("-").lower()
    words = [w for w in s.split("-") if w]
    if not words:
        return "社区工作流"
    # 去掉纯连接词/冗余
    _drop = {"with", "and", "for", "to", "from", "via", "using", "the", "a",
             "an", "of", "in", "on", "by", "at", "or", "your", "my"}
    words = [w for w in words if w not in _drop] or words
    out = ""
    for w in words:
        cand = (out + "-" + w) if out else w
        if len(cand) > max_len:
            break
        out = cand
    return out or "社区工作流"


def tech_bindings(name: str) -> list[str]:
    """返回名称里命中的技术集成（**排除可替换通道**）。"""
    n = strip_num_prefix(name).lower()
    hits = []
    for t in TECH_INTEGRATIONS:
        if t in n:
            # ⛔ 可替换通道不算技术绑定（WhatsApp ≠ 境外专用）
            if any(rc in t for rc in REPLACEABLE_CHANNELS):
                continue
            hits.append(t)
    return hits


def replaceable_channels(name: str) -> list[str]:
    """返回名称里命中的可替换通道。"""
    n = strip_num_prefix(name).lower()
    return [rc for rc in REPLACEABLE_CHANNELS if rc in n]


def business_hits(name: str) -> list[str]:
    """返回名称里命中的业务能力词。"""
    n = strip_num_prefix(name).lower()
    return [b for b in BUSINESS_CAPABILITIES if b in n]


def reject_reason(name: str) -> str:
    """明显不是门店场景 → 返回原因（空串 = 通过）。"""
    n = strip_num_prefix(name).lower()
    for r in REJECT_SCENARIOS:
        if r in n:
            return r
    return ""


def judge(name: str) -> dict:
    """
    ⭐ **通用性判定**（只判「技术绑定 vs 业务能力」，不判行业归属）

    返回：
      {
        "verdict": "generic" / "tech_bound" / "reject",
        "reason":  判定依据,
        "tech":    命中的技术集成,
        "biz":     命中的业务能力,
        "chan":    命中的可替换通道,
      }
    """
    _rej = reject_reason(name)
    if _rej:
        return {"verdict": "reject", "reason": f"非门店场景:{_rej}",
                "tech": [], "biz": [], "chan": []}
    _tech = tech_bindings(name)
    _biz = business_hits(name)
    _chan = replaceable_channels(name)
    if _biz and not _tech:
        _extra = f"，投递通道：{_chan[0]}" if _chan else ""
        return {"verdict": "generic",
                "reason": f"纯业务能力，无境外集成绑定{_extra}",
                "tech": [], "biz": _biz, "chan": _chan}
    if _biz and _tech:
        return {"verdict": "generic",
                "reason": f"业务能力为主，集成可替换（绑定：{_tech[0]}）",
                "tech": _tech, "biz": _biz, "chan": _chan}
    if _chan and not _biz:
        # ⭐ 可替换通道 + 无业务词 → 仍算 generic（通道可换）
        #   ⚠️ 但打【待观察】：它可能是"接了通道但没业务逻辑"的空壳
        return {"verdict": "generic",
                "reason": f"仅投递通道（{_chan[0]}），业务语义待观察",
                "tech": [], "biz": [], "chan": _chan}
    if _tech and not _biz:
        return {"verdict": "tech_bound",
                "reason": f"仅绑定境外集成（{_tech[0]}），无业务语义",
                "tech": _tech, "biz": [], "chan": _chan}
    return {"verdict": "generic", "reason": "未见明显绑定",
            "tech": [], "biz": [], "chan": _chan}
