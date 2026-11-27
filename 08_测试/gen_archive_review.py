# -*- coding: utf-8 -*-
"""
轮子归档评审清单生成器（人工评审用）
========================================

⭐ **需求依据（2026-11-27 决策层裁决）**
   「不合格轮子归档标记，不进入商家可用库」
   「模糊、介于两者之间的轮子：先放进公共池，打上【待观察】标签」

🧭 **设计原则**
   ① **只出清单，不自动下架** —— 归档判定是**人的决定**
   ② 每条给出**明确依据**（哪条判据命中）
   ③ 分三档：**建议归档** / **建议待观察** / **保留**
   ④ 生成后写进 `provenance.scope_note` 的备注区，
      但**状态不动**（status 仍 listed）→ 人工拍板后才改

用法：
    python 08_测试/gen_archive_review.py            # 生成清单
    python 08_测试/gen_archive_review.py --apply    # ⚠️ 仅对「明确归档」项执行归档
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from workflow_registry import get_asset_store, STATUS_OFFLINE  # noqa: E402

OUT_MD = ROOT / "00_架构设计" / "轮子归档评审清单.md"

#: ⭐ **归档判据**（国内实体商家视角）
#:   命中任一 → 建议归档
ARCHIVE_RULES = {
    "foreign_saas": {
        "label": "国外 SaaS 专用工具链",
        "why": "绑定国内商家用不到的平台（如 Telegram / Slack / Postgres）",
        "match": ["telegram", "slack", "postgres", "discord", "notion",
                  "airtable", "zapier"],
    },
    "dev_oriented": {
        "label": "开发者/技术团队向",
        "why": "面向软件研发场景，非门店经营场景",
        # ⛔ 词表用**多词组合**（2026-11-27 修误伤）
        #   单个 "code"/"git" 会子串误匹配（如 gitcode / codebase）
        #   → 只命中明确的开发者向表达
        "match": ["softdev", "soft_dev", "merge_node", "merge node",
                  "insert_excel_data_to", "error_handling", "handle_errors",
                  "api_key", "apikey", "debug", "单元测试", "接口调试",
                  "代码审查", "重构", "编程助手", "coding prompt",
                  "写代码", "代码生成"],
    },
    "overseas_scenario": {
        "label": "境外生活场景",
        "why": "绑定境外文化/服务场景（春联、拉丁语种等）",
        "match": ["春联", "chunlian", "portuguese", "daily_news", "news"],
    },
    # ⭐⭐⭐ **教程文章**（2026-11-27 阶段三补）
    #   `wwwzhouhui/dify-for-dsl` 的 dsl/ 目录里混着**教程文章**
    #   （`66-dify案例分享-…`、`手把手教你…`、`实测`）
    #   → 不是可执行工作流 → 对商家无用 → 归档
    "tutorial_article": {
        "label": "教程文章（非可执行工作流）",
        "why": "是写给开发者的教学文章/案例分享，不是商家能直接用的工作流",
        "match": ["案例分享", "手把手", "教程", "实测", "干货", "最佳实践",
                  "dify案例", "保姆级", "万字", "深度解析", "实战教程",
                  "工作流搭建教程"],
    },
}

#: ⭐ **待观察判据**（不归档，但打标看调用数据）
WATCH_RULES = {
    "no_slot": {
        "label": "无入参槽位",
        "why": "商家无从输入 → 实际调用率可能极低",
    },
    "generic_llm": {
        "label": "泛用 LLM 壳",
        "why": "只是通用问答壳，无门店业务语义",
    },
}

#: ⭐ **明确保留**（公共池通用能力，别误伤）
KEEP_HINTS = [
    "reply", "support", "summary", "extract", "translation", "optimiz",
    "content", "guardrail", "intent", "json", "file", "chart", "image",
    "video", "asr", "slug", "lang", "artifact", "运营一条龙", "ops_",
    # ── 2026-11-27 中文业务词补齐 ──
    #   中文源的「翻译 / 生图 / 润色 / 摘要 / 标题 / 文案」都是商家真实需求
    #   ⛔ 误判成「境外技术绑定」→ 整类归档（实测 85 条误伤）
    "翻译", "生图", "绘画", "润色", "摘要", "标题", "文案", "生成器",
    "助手", "表格", "文档", "知识库", "情感", "识别", "校对", "一致性",
    "播报", "语音", "表情", "海报", "logo", "封面", "卡片", "长文",
    "写作", "故事", "角色", "小红书", "seo", "wordpress", "ppt",
]


def _hits(text: str, words: list[str]) -> list[str]:
    t = (text or "").lower()
    return [w for w in words if w.lower() in t]


def review(rows: list[dict], store) -> list[dict]:
    """给每个社区轮子打归档建议。"""
    out = []
    for r in rows:
        wf = store.load(r["id"]) or {}
        prov = wf.get("provenance") or {}
        desc = wf.get("desc") or ""
        slots = [str(x.get("label") or "") for x in (wf.get("slots") or [])]
        # ⭐⭐⭐ **probe 必须包含 name**（2026-11-27 修 bug）
        #   原实现漏了 name → 判据从未看过轮子名
        #   → `66-dify案例分享-…` 这类**教程文章**判不出来
        # ⛔⭐⭐ **source 不进 probe**（2026-11-27 修 bug · 子串误匹配）
        #   `dzh-gitcode/dify-workflows` 里的 "git" + "code"
        #   → 把**所有中文源轮子**误判成「开发者/技术团队向」→ 17 条好轮子被归档
        #   → source 是溯源信息，不是业务语义 → 不该参与判据
        probe = " ".join([r["id"], str(r.get("name") or ""), desc,
                          prov.get("community_ref") or "",
                          " ".join(slots)])
        verdict = "keep"
        reasons: list[str] = []
        # ⭐⭐⭐ **教程文章优先级最高**（2026-11-27 补）
        #   `wwwzhouhui/dify-for-dsl` 的 dsl/ 目录混着**教学文章**
        #   （`66-dify案例分享-…`）→ 不是可执行工作流 → 归档
        #   ⛔ 必须在 KEEP_HINTS 之前判：这些文章名里常含"dify/工作流"等词
        _tut = _hits(probe, ARCHIVE_RULES["tutorial_article"]["match"])
        if _tut:
            out.append({
                "id": r["id"], "name": r.get("name") or "",
                "desc": desc, "slots": slots,
                "scope": prov.get("scope") or "",
                "industry_tag": prov.get("industry_tag") or "",
                "status": r.get("status") or "",
                "verdict": "archive",
                "reasons": [f"{ARCHIVE_RULES['tutorial_article']['label']}"
                            f"（命中：{', '.join(_tut[:3])}）"
                            f"—— {ARCHIVE_RULES['tutorial_article']['why']}"],
                "source": prov.get("source") or "",
                "url": prov.get("url") or "",
            })
            continue
        # ⭐⭐⭐ **KEEP_HINTS 优先级高于其余归档规则**（2026-11-27 修 bug）
        #   实测：中文源里 `翻译` / `生图` / `润色` / `摘要` / `标题` 整类被判归档
        #   → 但这些都是**商家真实需求**（裁决公共池示例就有「图片生图」）
        #   → 技术绑定 ≠ 业务能力 → 命中 KEEP_HINTS 一律保留
        _keep = _hits(probe, KEEP_HINTS)
        if _keep:
            out.append({
                "id": r["id"], "name": r.get("name") or "",
                "desc": desc, "slots": slots,
                "scope": prov.get("scope") or "",
                "industry_tag": prov.get("industry_tag") or "",
                "status": r.get("status") or "",
                "verdict": "keep",
                "reasons": [f"通用业务能力（命中：{', '.join(_keep[:3])}）—— 不归档"],
                "source": prov.get("source") or "",
                "url": prov.get("url") or "",
            })
            continue
        for _code, _r in ARCHIVE_RULES.items():
            _h = _hits(probe, _r["match"])
            if _h:
                verdict = "archive"
                reasons.append(f"{_r['label']}（命中：{', '.join(_h[:3])}）"
                               f"—— {_r['why']}")
                break
        if verdict == "keep":
            for _code, _r in WATCH_RULES.items():
                if _code == "no_slot" and not slots:
                    verdict = "watch"
                    reasons.append(f"{_r['label']}—— {_r['why']}")
                    break
                if _code == "generic_llm":
                    if (not slots and
                            any(k in probe.lower()
                                for k in ("chatgpt_clone", "thinking",
                                          "思考助手"))):
                        verdict = "watch"
                        reasons.append(f"{_r['label']}—— {_r['why']}")
                        break
        out.append({
            "id": r["id"],
            "name": r.get("name") or "",
            "desc": desc,
            "slots": slots,
            "scope": prov.get("scope") or "",
            "industry_tag": prov.get("industry_tag") or "",
            "status": r.get("status") or "",
            "verdict": verdict,
            "reasons": reasons,
            "source": prov.get("source") or "",
            "url": prov.get("url") or "",
        })
    return out


def to_markdown(rows: list[dict]) -> str:
    L = ["# 轮子归档评审清单（人工拍板用）", ""]
    L.append("> 可控数字员工｜门店商家智能工具平台 · **2026-11-27**")
    L.append(">")
    L.append("> ⛔ **本清单只给建议，不自动下架**")
    L.append("> → 归档是**人的决定**：平台方看过理由再拍")
    L.append("> → 归档 = `status=offline` → 商家端自动看不见，资产与溯源保留")
    L.append("> → 模糊的**不丢弃**，打【待观察】看调用数据再决定")
    L.append("")
    L.append("---")
    L.append("")
    for title, code, note in (
        ("一、建议归档（对国内实体商家无价值）", "archive",
         "绑定了商家用不到的境外工具链 / 开发者场景 / 境外生活场景"),
        ("二、建议待观察（不归档，打标看调用数据）", "watch",
         "结构可用但可能没人用 —— 保留可见，等真实调用数据说话"),
        ("三、建议保留（公共池通用能力）", "keep",
         "通用工具，别误伤"),
    ):
        g = [r for r in rows if r["verdict"] == code]
        L.append(f"## {title}")
        L.append("")
        L.append(f"> {note}")
        L.append("")
        if not g:
            L.append("（无）")
            L.append("")
            continue
        L.append("| # | 轮子 ID | 名称 | 判定依据 | 入参 |")
        L.append("|---|---|---|---|---|")
        for i, r in enumerate(g, 1):
            rs = "<br>".join(r["reasons"]) or "—"
            sl = ", ".join(r["slots"]) or "（无）"
            L.append(f"| {i} | `{r['id']}` | {r['name']} | {rs} | {sl} |")
        L.append("")
    L.append("---")
    L.append("")
    L.append("## 四、执行归档（人工拍板后）")
    L.append("")
    L.append("```bash")
    L.append("# ⚠️ 先看清清单，确认无误再执行")
    L.append("python 08_测试/gen_archive_review.py            # 只出清单")
    L.append("python 08_测试/gen_archive_review.py --apply    # 对「建议归档」执行")
    L.append("")
    L.append("# 归档后验证")
    L.append("python 08_测试/test_workflow_assets.py   # 商家端看不到已下线轮子")
    L.append("python 08_测试/run_all.py")
    L.append("```")
    L.append("")
    L.append("## 五、归档不是删除")
    L.append("")
    L.append("| 项 | 归档后 |")
    L.append("|---|---|")
    L.append("| 商家端可见 | ❌ 看不见（`list_for_merchant` 只返 `listed`）|")
    L.append("| 资产文件 | ✅ 保留 |")
    L.append("| 溯源链接 | ✅ 保留 |")
    L.append("| 审计记录 | ✅ 保留 |")
    L.append("| 可随时恢复 | ✅ 改回 `status=listed` 即可 |")
    L.append("")
    return "\n".join(L)


def main() -> int:
    apply = "--apply" in sys.argv
    store = get_asset_store()
    rows = [r for r in store.list(limit=100000)
            if r.get("prov_type") == "community_import"]
    rev = review(rows, store)

    counts = {}
    for r in rev:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1

    OUT_MD.write_text(to_markdown(rev), encoding="utf-8")
    print(f"✅ 评审清单已生成：{OUT_MD}")
    print(f"   社区轮子 {len(rev)} 条 → 建议归档 {counts.get('archive', 0)}"
          f" / 待观察 {counts.get('watch', 0)} / 保留 {counts.get('keep', 0)}")

    if apply:
        _do = [r for r in rev if r["verdict"] == "archive"]
        if not _do:
            print("   无建议归档项，跳过")
            return 0
        print(f"\n⚠️ 执行归档 {len(_do)} 条：")
        ok = 0
        for r in _do:
            _res = store.set_status(r["id"], STATUS_OFFLINE)
            if _res.get("ok"):
                ok += 1
                print(f"   ✅ {r['id']}")
            else:
                print(f"   ❌ {r['id']}: {_res.get('error')}")
        print(f"\n   归档成功 {ok}/{len(_do)}")
    else:
        print("   （未执行归档；加 --apply 才会真的下架）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
