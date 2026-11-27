# -*- coding: utf-8 -*-
"""
轮子搜集清单配置（阶段③ · 海量搜刮）
==========================================

⭐ **需求依据（2026-11-27 决策层裁决 · 第四条）**
   「检索初筛提示词（搜集agent使用，避免漏轮子）」

🧭 **本文件是「搜索什么」的唯一事实源**
   → 搜集 agent 按这里的清单逐条检索
   → 每个条目都带**判定提示词**（公共池 / 行业包 / 待观察）
   → 覆盖**全实体商家赛道**，不限于美业/餐饮

⛔ **铁律**
   ① **先收下，后判定** —— 拉取时不预判归属，全部收下过转换+守卫预检
   ② **不因行业词就丢** —— 第一眼看到行业词 ≠ 行业包
   ③ **模糊不丢弃** —— 公共池 + 【待观察】
   ④ **必须人工审核才上架**

用法：
    python 08_测试/gen_harvest_plan.py           # 输出检索计划（Markdown）
    python 08_测试/gen_harvest_plan.py --json    # 输出 JSON（给搜集 agent 读）
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_MD = ROOT / "00_架构设计" / "轮子搜集检索计划.md"

# ══════════════════════════════════════════════════════════════════════
#  一、检索目标
# ══════════════════════════════════════════════════════════════════════
GOAL = (
    "寻找适合**线下实体商家**使用的工作流（Flowise / N8n / Langflow）。"
    "**优先寻找**：不绑定特定行业、所有门店商家都能复用的通用自动化轮子。"
)

#: ⭐ **三个判定问题**（每个搜到的轮子都要过一遍）
JUDGE_QUESTIONS = [
    "这个工作流**去掉行业专有名词之后**，其他门店也能直接用？"
    "能 → 公共池（public）",
    "是否**必须**依赖该行业独有的业务流程、合规要求、专属术语？"
    "是 → 行业包（industry）",
    "不好判断、边界模糊？先打上**公共池 + 待观察**标签，"
    "保留给全商家可见，后续看调用数据再调整",
]

#: ⭐ **通用方向关键词**（优先搜这些 —— 公共池是基础工具箱）
GENERIC_KEYWORDS = [
    "客户回访", "消息定时发送", "AI话术生成", "客户咨询应答",
    "好评差评处理", "预约提醒", "客户档案整理", "文本摘要",
    "信息提取", "表格处理", "海报文案", "朋友圈营销", "自动回执",
    "工单记录", "素材整理", "关键词筛选", "内容改写", "FAQ知识库",
    "消息通知", "客户跟进", "表单解析",
]

#: ⭐ **细分行业关键词**（兜底补充 —— 抓到后先判断能否通用，再归行业包）
INDUSTRY_KEYWORDS = [
    ("美业", "美业"), ("餐饮", "餐饮"), ("奶茶", "餐饮"),
    ("零售便利店", "零售"), ("教培托管", "教培"),
    ("汽修保养", "汽修"), ("宠物门店", "宠物"), ("母婴店", "母婴"),
    ("养生馆", "美业"), ("健身房", "健身"), ("照相馆", "其他"),
    ("家政保洁", "家政"), ("装修门店", "其他"), ("眼镜店", "其他"),
    ("口腔诊所", "其他"), ("药店", "其他"), ("鲜花婚庆", "其他"),
    ("民宿酒店", "其他"), ("图文打印", "其他"), ("生鲜门店", "零售"),
]

#: ⭐ **来源仓库**（已知可用的公开仓库，起步用）
SOURCE_REPOS = [
    {
        "platform": "flowise",
        "repo": "jdev-king/general-flowise-agents",
        "note": "通用 Flowise 智能体集（客服/内容创作/票据提取/调研）",
    },
    {
        "platform": "dify",
        "repo": "aircrushin/awesome-dify-workflow",
        "note": "Dify 工作流合集（DSL 导出，可直接转换）",
    },
    {
        "platform": "langflow",
        "repo": None,
        "note": "⏳ 待补充：Langflow 官方模板库 / 社区示例集",
    },
    {
        "platform": "n8n",
        "repo": None,
        "note": "⏳ 待补充：n8n 官方模板库（注意：大量是开发者向，要过滤）",
    },
]


def build_plan() -> dict:
    return {
        "goal": GOAL,
        "judge_questions": JUDGE_QUESTIONS,
        "generic_keywords": GENERIC_KEYWORDS,
        "industry_keywords": [{"kw": k, "suggest_tag": t}
                              for k, t in INDUSTRY_KEYWORDS],
        "source_repos": SOURCE_REPOS,
        "pipeline": [
            "① 拉取（不预判归属，全部收下）",
            "② 转换器解析（workflow_converter.convert_any）",
            "③ 守卫预检（workflow_guard.validate_workingflow, for_listing=True）",
            "④ 二次标签评审（定 scope/industry_tag/scope_note）",
            "⑤ 提示词本地化复核（wheel_prompt_zh + localize_wheel_prompts）",
            "⑥ 业务适配校验（人工）",
            "⑦ 全量回归 + 双端实测（run_all + _visibility_e2e + CDP）",
            "⑧ 人工审核通过 → 准入上架（ingest_wheels）",
            "⑨ 不合格 → 归档标记（status=offline，不进商家可用库）",
        ],
        "hard_rules": [
            "⛔ 禁止自动上架 —— 人工审核通过才上架",
            "⛔ 禁止因为第一眼看到行业词就直接丢进行业包",
            "⛔ 模糊的轮子先落公共池 + 待观察，不丢弃",
            "⛔ 每条必须保留原始 github 链接 + url_kind",
        ],
    }


def to_markdown(p: dict) -> str:
    L = ["# 轮子搜集检索计划（阶段③）", ""]
    L.append("> 可控数字员工｜门店商家智能工具平台 · **2026-11-27**")
    L.append(">")
    L.append("> ⛔ **由 `08_测试/gen_harvest_plan.py` 生成** —— 改配置不改文档")
    L.append("")
    L.append("---")
    L.append("")
    L.append("## 一、检索目标")
    L.append("")
    L.append(p["goal"])
    L.append("")
    L.append("## 二、筛选判断提示词（每个搜到的轮子都要过）")
    L.append("")
    for i, q in enumerate(p["judge_questions"], 1):
        L.append(f"{i}. {q}")
    L.append("")
    L.append("## 三、通用方向关键词（**优先搜** —— 公共池是基础工具箱）")
    L.append("")
    L.append("| # | 关键词 | # | 关键词 |")
    L.append("|---|---|---|---|")
    _gk = p["generic_keywords"]
    half = (len(_gk) + 1) // 2
    for i in range(half):
        a = _gk[i]
        b = _gk[i + half] if i + half < len(_gk) else ""
        L.append(f"| {i + 1} | {a} | {i + 1 + half} | {b} |")
    L.append("")
    L.append("## 四、细分行业关键词（兜底补充）")
    L.append("")
    L.append("> ⛔ 抓到后**优先判断能否通用**，能通用就归公共池")
    L.append("")
    L.append("| # | 关键词 | 建议行业标签 |")
    L.append("|---|---|---|")
    for i, it in enumerate(p["industry_keywords"], 1):
        L.append(f"| {i} | {it['kw']} | {it['suggest_tag']} |")
    L.append("")
    L.append("## 五、来源仓库（起步用）")
    L.append("")
    L.append("| 平台 | 仓库 | 说明 |")
    L.append("|---|---|---|")
    for r in p["source_repos"]:
        L.append(f"| {r['platform']} | "
                 f"{('`' + r['repo'] + '`') if r['repo'] else '⏳ 待补充'} | "
                 f"{r['note']} |")
    L.append("")
    L.append("## 六、入库流水线（每批必走）")
    L.append("")
    for i, s in enumerate(p["pipeline"], 1):
        L.append(f"{s}")
    L.append("")
    L.append("## 七、硬规则")
    L.append("")
    for r in p["hard_rules"]:
        L.append(f"- {r}")
    L.append("")
    L.append("## 八、检索覆盖范围（全实体商家赛道）")
    L.append("")
    L.append("零售、教培、汽修、宠物、母婴、养生馆、健身房、照相馆、家政、"
             "装修、眼镜店、口腔门店、药店、鲜花店、酒店民宿、仓储门店、图文打印")
    L.append("")
    L.append("---")
    L.append("")
    L.append("## 九、执行入口")
    L.append("")
    L.append("```bash")
    L.append("python 08_测试/gen_harvest_plan.py --json "
             "> 搜集计划.json")
    L.append("")
    L.append("# 手动检索关键词（按 plan 逐条走）")
    L.append("# 拉到的原始文件放进：08_测试/_samples/community/")
    L.append("python 08_测试/ingest_wheels.py --only-community")
    L.append("python 08_测试/gen_wheel_ledger.py")
    L.append("```")
    L.append("")
    return "\n".join(L)


def main() -> int:
    plan = build_plan()
    if "--json" in sys.argv:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0
    OUT_MD.write_text(to_markdown(plan), encoding="utf-8")
    print(f"✅ 检索计划已生成：{OUT_MD}")
    print(f"   通用关键词 {len(plan['generic_keywords'])} 个 / "
          f"行业关键词 {len(plan['industry_keywords'])} 个 / "
          f"判定问题 {len(plan['judge_questions'])} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
