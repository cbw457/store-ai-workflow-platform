# -*- coding: utf-8 -*-
"""
公共池能力盘点（只读分析）
============================

⭐ **用途**
   决策层要求「公共池定位：商家基础工具箱，优先保证公共池丰富好用」
   → 需要一份**按业务能力**的盘点，回答「商家到底能用哪些能力」
   ⛔ **只读**，不改库、不改状态

🧭 **能力分类（对齐决策层裁决第3条的公共池示例）**
   ① 客户沟通/话术  ② 内容/文案创作  ③ 文档/信息提取  ④ 客户档案/回访
   ⑤ 消息/定时提醒  ⑥ 数据/分析     ⑦ 自动化/集成        ⑧ 翻译/多语言
   ⑨ 营销/种草      ⑩ 开发者向（应归档）

用法：
    python 08_测试/capability_audit.py            # 打印
    python 08_测试/capability_audit.py --json     # 给程序读
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from workflow_registry import get_asset_store   # noqa: E402

#: ⭐ **业务能力分类**（中英文关键词都收）
CAPABILITIES = {
    "客户沟通/话术": [
        "回复", "话术", "应答", "问答", "faq", "客服", "咨询", "沟通",
        "差评", "投诉", "reply", "response", "support", "customer",
        "intent", "意图", "question", "answer",
    ],
    "内容/文案创作": [
        "文案", "文章", "博客", "blog", "标题", "朋友圈", "小红书",
        "种草", "poster", "海报", "script", "脚本", "写作", "润色",
        "content", "copy", "seo", "headline", "article", "story",
        "故事", "角色", "封面", "卡片", "card", "长文",
    ],
    "文档/信息提取": [
        "提取", "摘要", "解析", "读取", "pdf", "excel", "表格", "csv",
        "发票", "文件", "ocr", "文档", "知识库", "extract", "summary",
        "parse", "read", "file", "document", "knowledge", "json",
    ],
    "客户档案/回访": [
        "档案", "记录", "回访", "跟进", "crm", "登记", "客户信息",
        "profile", "record", "follow", "history", "备忘",
    ],
    "消息/定时提醒": [
        "定时", "通知", "消息", "推送", "提醒", "预约", "预定",
        "schedule", "cron", "notif", "message", "push", "remind",
        "booking", "timer", "生日",
    ],
    "数据/分析": [
        "分析", "图表", "报表", "数据", "统计", "关键词", "看板",
        "analy", "chart", "statistic", "keyword", "提取数据", "复盘",
        "考核", "体测",
    ],
    "自动化/集成": [
        "自动", "集成", "流程", "mcp", "智能体", "bot", "agent",
        "auto", "integration", "workflow", "api",
    ],
    "翻译/多语言": [
        "翻译", "中译英", "英译中", "译", "language", "translat",
        "lang", "一致性",
    ],
    "营销/种草运营": [
        "营销", "活动", "追单", "预热", "清仓", "上新", "促销",
        "campaign", "promo", "season", "活动",
    ],
    "语音/图像": [
        "语音", "播报", "tts", "asr", "生图", "绘画", "图像", "video",
        "视频", "image", "音频", "转写",
    ],
}

#: ⭐ **开发者向**（对门店商家无用 → 归档候选）
DEV_ONLY = [
    "coding", "代码", "merge_node", "merge node", "devops", "debug",
    "api_key", "python coding", "git", "训练数据", "training data",
    "游戏", "game", "成就", "排行榜", "战绩",
]


def main() -> int:
    store = get_asset_store()
    rows = store.list(limit=100000)
    listed = [r for r in rows if r.get("status") == "listed"]

    buckets = defaultdict(list)
    devonly = []
    for r in listed:
        wf = store.load(r.get("id") or "") or {}
        text = " ".join([
            str(wf.get("name") or ""), str(wf.get("desc") or ""),
            " ".join(str(t) for t in (wf.get("tags") or [])),
        ]).lower()
        if any(k in text for k in DEV_ONLY):
            devonly.append(r["id"])
            continue
        placed = False
        for cap, kws in CAPABILITIES.items():
            if any(k in text for k in kws):
                buckets[cap].append(r["id"])
                placed = True
                break
        if not placed:
            buckets["未归类"].append(r["id"])

    total = len(listed)
    print(f"上架轮子 {total} 个（公共池 {sum(1 for r in listed if r.get('industry_tag') == '通用')}"
          f" / 行业包 {sum(1 for r in listed if r.get('industry_tag') != '通用')}）")
    print(f"\n按业务能力：")
    for cap, ids in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
        print(f"  {cap:16} {len(ids):4}")
    print(f"\n开发者向（归档候选） {len(devonly)}")
    if "--json" in sys.argv:
        out = {cap: ids for cap, ids in buckets.items()}
        out["_devonly"] = devonly
        print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
