# -*- coding: utf-8 -*-
"""
n8n 轮子提示词本地化器（阶段三新增）
======================================

⭐ **需求依据（2026-11-27 决策层裁决第②条）**
   「滚动复核存量25个社区轮子本地化适配」
   + 阶段三新增的 n8n 轮子**同样要本地化**（不然商家端看到英文提示词）

🧭 **为什么需要「通用本地化器」**
   社区 n8n 模板有 **1.3 万个**，不可能逐个人工写中文提示词
   → 但提示词是**轮子的核心业务语义**
   → ⭐ 解法：**按业务能力自动生成中文商家版提示词**
     · 从轮子的「业务能力关键词」推导角色
     · 从入参槽位生成「商家提供的信息」段
     · 套用平台统一的门店合规口径

⛔ **只改 prompt**（与既有本地化执行器同一纪律）
   · 结构 / 入参 / 溯源 / 行业挂载 **一律不动**
   · 变量引用 `{{#node.var#}}` **逐条保留**

用法：
    python 08_测试/localize_n8n_prompts.py            # 改写并落盘
    python 08_测试/localize_n8n_prompts.py --check    # 只检查
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))
sys.path.insert(0, str(ROOT / "08_测试"))

from workflow_registry import get_asset_store          # noqa: E402
from workflow_guard import validate_workflow            # noqa: E402
from asset_lock import asset_write_lock                 # noqa: E402
from wheel_naming import judge                         # noqa: E402

#: ⭐ **业务能力 → 中文角色**（按关键词匹配）
ROLE_BY_CAPABILITY = [
    (["reply", "respond", "answer", "faq", "support", "chatbot", "chat"],
     "门店在线客服"),
    (["review", "rating", "feedback", "sentiment", "moderat", "complain"],
     "门店评价处理助手"),
    (["post", "caption", "copy", "social", "instagram", "tiktok",
      "linkedin", "facebook", "twitter", "meme"],
     "门店社媒内容创作助手"),
    (["blog", "article", "newsletter", "seo", "content"],
     "门店内容策划助手"),
    (["lead", "prospect", "outreach", "enrich", "scrape", "contact"],
     "门店客户线索助手"),
    (["classif", "categoriz", "tag", "label", "segment", "score", "rank"],
     "门店信息归类助手"),
    (["extract", "parse", "summary", "summar", "analyz", "data"],
     "门店信息处理助手"),
    (["translate", "translat"],
     "门店内容翻译助手"),
    (["schedule", "cron", "remind", "alert", "notify", "notification",
      "follow", "appointment", "booking"],
     "门店提醒与跟进助手"),
    (["invoice", "receipt", "quotation", "quote", "estimate", "order",
      "payment", "invoice"],
     "门店单据处理助手"),
    (["image", "photo", "poster", "banner", "video", "thumbnail"],
     "门店素材创作助手"),
    (["prompt", "optimiz", "rewrite", "rephrase"],
     "门店提示词优化助手"),
    (["voice", "transcri", "audio", "speech", "tts"],
     "门店语音处理助手"),
    (["report", "chart", "dashboard", "statistic", "analytic"],
     "门店经营分析助手"),
    (["form", "survey", "poll", "questionnaire"],
     "门店表单处理助手"),
]

#: ⭐ **平台统一合规口径**（与既有本地化保持一致）
COMPLIANCE = (
    "· 不使用绝对化用语（「最」「第一」「国家级」等）\n"
    "· 不虚构销量、评价、案例\n"
    "· 需要留余地时用「通常」「大部分顾客反馈」\n"
    "· 不承诺效果、不做医疗/金融/法律结论"
)


def _has_caps(text: str) -> tuple[str, list[str]]:
    """按业务能力关键词判角色。"""
    t = (text or "").lower()
    for caps, role in ROLE_BY_CAPABILITY:
        hit = [c for c in caps if c in t]
        if hit:
            return role, hit
    return "门店经营助手", []


def build_prompt(wf: dict, node: dict, original: str) -> str | None:
    """
    ⭐ 生成中文商家版提示词（保留变量引用）。

    ⛔ 返回 None = 不改（避免无脑覆盖已经是中文的提示词）
    """
    orig = str(original or "")
    # 已是中文商家语境 → 不动
    _cjk = len(re.findall(r"[\u4e00-\u9fff]", orig))
    if _cjk >= 20:
        return None
    # ⭐ 中文占比够高（≥20%）也视为已本地化 → 不动
    #   （中文源里有些提示词中英混排，整体已可读 → 不该无脑覆盖）
    if orig and _cjk * 100 // max(1, len(orig)) >= 20:
        return None
    # 变量引用必须逐条保留
    refs = re.findall(r"\{\{[^}]+\}\}", orig)
    _slots = [str(s.get("label") or s.get("key") or "")
              for s in (wf.get("slots") or [])
              if isinstance(s, dict)]
    _name = str(wf.get("name") or "")
    _tags = " ".join(str(t) for t in (wf.get("tags") or []))
    _role, _caps = _has_caps(f"{_name} {_tags} {orig[:400]}")
    L = [f"# 角色\n你是{_role}，负责完成商家交代的这件事。"]
    if _slots:
        L.append("# 商家提供的信息")
        for _s in _slots:
            L.append(f"- {_s}")
    L.append("# 要求")
    L.append("1. 先用商家给的信息，不编造事实")
    L.append("2. 输出可以直接用的成品，不要写过程说明")
    L.append("3. 结构清晰、长度适中")
    if refs:
        L.append("# 上下文")
        for _r in refs:
            L.append(f"- {_r}")
    L.append("# 合规红线")
    L.append(COMPLIANCE)
    _out = "\n".join(L)
    # ⛔ 原提示词里的变量引用逐条保留（防断链）
    for _r in refs:
        if _r not in _out:
            _out += f"\n{_r}"
    return _out


def main() -> int:
    check_only = "--check" in sys.argv
    store = get_asset_store()
    rows = store.list(limit=100000)
    changed_a = changed_n = 0
    viol = []
    for r in rows:
        aid = r.get("id") or ""
        if r.get("prov_type") != "community_import":
            continue
        wf = store.load(aid)
        if not wf:
            continue
        # ⭐⭐⭐ **覆盖所有社区轮子**（2026-11-27 扩范围）
        #   原只处理 ScraperNode 源 → 中文 Dify 源里提示词偏英文的漏掉
        #   → 统一处理：只要是社区导入且提示词中文占比不足就改写
        new_wf = None
        touched = 0
        for n in (wf.get("nodes") or []):
            if n.get("type") != "llm":
                continue
            _old = str(n.get("prompt") or "")
            _new = build_prompt(wf, n, _old)
            if not _new:
                continue
            if new_wf is None:
                new_wf = {k: v for k, v in wf.items()}
                new_wf["nodes"] = [dict(x) for x in (wf.get("nodes") or [])]
            for _m in new_wf["nodes"]:
                if _m.get("id") == n.get("id"):
                    _m["prompt"] = _new
                    break
            touched += 1
        if not touched:
            continue
        # ⛔ 只改 prompt 的越界检查
        _old_sig = [(x.get("id"), x.get("type"), x.get("label"))
                    for x in (wf.get("nodes") or [])]
        _new_sig = [(x.get("id"), x.get("type"), x.get("label"))
                    for x in (new_wf.get("nodes") or [])]
        if _old_sig != _new_sig:
            viol.append((aid, "节点结构被改"))
            continue
        _st = new_wf.get("status")
        new_wf["status"] = "draft"
        v = validate_workflow(new_wf, for_listing=True)
        new_wf["status"] = _st
        if not v["ok"]:
            viol.append((aid, f"守卫不通过 {v['errors'][:1]}"))
            continue
        changed_a += 1
        changed_n += touched
        print(f"  ✅ {aid[:40]:42} 改 {touched} 个提示词")
        if not check_only:
            try:
                with asset_write_lock("localize_n8n"):
                    store.save(new_wf, validate_strict=False)
            except Exception as e:
                viol.append((aid, f"保存失败 {e}"))
                print(f"     ❌ {e}")
    print(f"\n改写轮子 {changed_a} 个，提示词 {changed_n} 条")
    if viol:
        print(f"⛔ 越界/失败 {len(viol)} 条：{viol[:5]}")
        return 1
    print("✅ 越界改动 0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
