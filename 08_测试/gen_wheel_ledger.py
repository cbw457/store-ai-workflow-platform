# -*- coding: utf-8 -*-
"""
轮子资产台账生成器（可核验溯源 · 持续扩容）
================================================

⭐ **需求依据（2026-11-27 决策层裁决）**
   「每条入库轮子保留原始 github 链接，url_kind 区分【整体来源】/【结构参考】，
     台账持续扩容，每一条都留可核验溯源标记。」

🧭 **设计原则**
   ① **台账从库里生成，不手写** → 永远与真实资产一致（不会漂移）
   ② **可核验** → 每条都带原始 github 链接 + url_kind 语义
   ③ **持续扩容** → 库内新增轮子 → 重跑本脚本 → 台账自动扩
   ④ **分类可见** → 公共池 / 行业包 一眼分明

用法：
    python 08_测试/gen_wheel_ledger.py            # 生成 Markdown 台账
    python 08_测试/gen_wheel_ledger.py --check    # 只校验不写
    python 08_测试/gen_wheel_ledger.py --json     # 输出 JSON（给程序读）
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from workflow_registry import get_asset_store   # noqa: E402

LEDGER_MD = ROOT / "00_架构设计" / "轮子资产台账.md"

#: ⭐ **url_kind 中文释义**（台账里写清楚，避免歧义）
URL_KIND_CN = {
    "source": "整体来源（该轮子整体来自此链接）",
    "structure_reference": "结构参考（仅结构与提示词范式参考此仓库）",
}

#: ⭐ **scope 中文释义**
SCOPE_CN = {
    "public": "公共池",
    "industry": "行业包",
}


def collect() -> list[dict]:
    """从库里收集全部轮子（带完整分类与溯源）。"""
    store = get_asset_store()
    rows = store.list(limit=100000)
    out = []
    for r in rows:
        aid = r.get("id") or ""
        wf = store.load(aid) or {}
        prov = wf.get("provenance") or {}
        out.append({
            "id": aid,
            "name": r.get("name") or "",
            "desc": r.get("desc") or "",
            "scene": r.get("scene") or "",
            "scene_name": r.get("scene_name") or "",
            "status": r.get("status") or "",
            "industries": r.get("industries") or [],
            "scope": prov.get("scope") or r.get("scope") or "",
            "industry_tag": prov.get("industry_tag") or r.get("industry_tag") or "",
            "scope_note": prov.get("scope_note") or r.get("scope_note") or "",
            "prov_type": prov.get("type") or "",
            "prov_source": prov.get("source") or "",
            "url": prov.get("url") or "",
            "url_kind": prov.get("url_kind") or "",
            "community_ref": prov.get("community_ref") or "",
            "imported_at": prov.get("imported_at") or "",
            "node_count": r.get("node_count") or 0,
            "slot_count": r.get("slot_count") or 0,
            "output_provenance": wf.get("output_provenance") or "",
        })
    out.sort(key=lambda x: (x["scope"] != "public", x["industry_tag"],
                            x["id"]))
    return out


def to_markdown(rows: list[dict]) -> str:
    """生成台账 Markdown。"""
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    pub = [r for r in rows if r["scope"] == "public"]
    ind = [r for r in rows if r["scope"] == "industry"]
    tags: dict[str, int] = {}
    for r in rows:
        tags[r["industry_tag"] or "（未标）"] = tags.get(
            r["industry_tag"] or "（未标）", 0) + 1

    L: list[str] = []
    L.append("# 轮子资产台账（可核验溯源 · 持续扩容）")
    L.append("")
    L.append(f"> 可控数字员工｜门店商家智能工具平台 · "
             f"生成时间 **{ts}**")
    L.append(">")
    L.append("> ⛔ **本台账由 `08_测试/gen_wheel_ledger.py` 从资产库自动生成**")
    L.append("> → 库内新增轮子 → 重跑脚本 → 台账自动扩容（不会手写漂移）")
    L.append("")
    L.append("---")
    L.append("")
    L.append("## 一、总览")
    L.append("")
    L.append("| 项 | 数量 |")
    L.append("|---|---|")
    L.append(f"| 轮子总数 | **{len(rows)}** |")
    L.append(f"| 公共池（public） | **{len(pub)}** |")
    L.append(f"| 行业包（industry） | **{len(ind)}** |")
    for t, n in sorted(tags.items(), key=lambda kv: -kv[1]):
        L.append(f"| └ 行业标签：{t} | {n} |")
    L.append("")
    L.append("### 公共池 vs 行业包（定位）")
    L.append("")
    L.append("| 池 | 定位 | 判定标准 |")
    L.append("|---|---|---|")
    L.append("| **公共池** | 商家基础工具箱（优先保证丰富好用） | "
             "不绑定特定行业术语/业务规则/行业流程 |")
    L.append("| **行业包** | 增值补充（叠加在通用能力之上） | "
             "依赖行业独有业务逻辑/专有名词/特有流程 |")
    L.append("")
    L.append("### url_kind 语义（不可混用）")
    L.append("")
    L.append("| 值 | 含义 |")
    L.append("|---|---|")
    for k, v in URL_KIND_CN.items():
        L.append(f"| `{k}` | {v} |")
    L.append("")

    for title, group, note in (
        ("二、公共池轮子（public）", pub,
         "全行业通用，绝大多数实体商家都能用，不限行业"),
        ("三、行业包轮子（industry）", ind,
         "强绑定特定行业专属流程/术语/合规，锦上添花的增值能力"),
    ):
        L.append(f"## {title}")
        L.append("")
        L.append(f"> {note}")
        L.append("")
        if not group:
            L.append("（暂无）")
            L.append("")
            continue
        L.append("| # | 轮子 ID | 名称 | 行业标签 | 溯源类型 | url_kind | "
                 "原始链接 | 节点 | 入参 |")
        L.append("|---|---|---|---|---|---|---|---|---|")
        for i, r in enumerate(group, 1):
            url = r["url"] or ""
            url_md = (f"[{url[:52]}…]({url})" if len(url) > 52
                      else (f"[{url}]({url})" if url else "—"))
            L.append(
                f"| {i} | `{r['id']}` | {r['name']} | "
                f"{r['industry_tag'] or '—'} | {r['prov_type'] or '—'} | "
                f"`{r['url_kind'] or '—'}` | {url_md} | "
                f"{r['node_count']} | {r['slot_count']} |")
        L.append("")

    L.append("---")
    L.append("")
    L.append("## 四、溯源核验方法")
    L.append("")
    L.append("```bash")
    L.append("# 1) 按 url_kind 逐条核对链接可访问")
    L.append("python 08_测试/gen_wheel_ledger.py --json "
             "> 轮子台账.json")
    L.append("")
    L.append("# 2) 核对库内分类标签齐全（守卫已覆盖）")
    L.append("python 08_测试/test_guardrails.py   # G39 组")
    L.append("")
    L.append("# 3) 核对入库链路端到端")
    L.append("python 08_测试/ingest_wheels.py")
    L.append("```")
    L.append("")
    L.append("## 五、扩容规则（持续）")
    L.append("")
    L.append("| # | 规则 |")
    L.append("|---|---|")
    L.append("| 1 | 存量不是上限 —— 持续新增导入 Flowise / N8n / Langflow 来源 |")
    L.append("| 2 | 每批必走：转换器解析 → 守卫预检 → 提示词本地化复核 → "
             "业务适配校验 → 全量回归+双端实测 → 人工审核 → 准入上架 |")
    L.append("| 3 | 不合格轮子**归档标记**（status=offline），不进商家可用库 |")
    L.append("| 4 | 二次标签评审定归属：通用→公共池；强行业绑定→行业包；"
             "模糊→公共池+待观察（不丢弃） |")
    L.append("| 5 | 每条保留原始 github 链接 + url_kind，**禁止自动上架** |")
    L.append("")
    return "\n".join(L)


def main() -> int:
    check_only = "--check" in sys.argv
    as_json = "--json" in sys.argv
    rows = collect()

    # ── 自检：分类与溯源必须齐全 ──
    bad = []
    for r in rows:
        if (r["scope"] not in ("public", "industry")
                or not r["industry_tag"]
                or not r["scope_note"]
                or r["url_kind"] not in ("source", "structure_reference")):
            bad.append(r["id"])
        if r["prov_type"] == "community_import" and not r["url"]:
            bad.append(r["id"] + "(缺链接)")
    if bad:
        print(f"⛔ 台账自检失败（{len(bad)} 条不合格）：{bad[:5]}")
        return 1

    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    md = to_markdown(rows)
    if check_only:
        print(f"✅ 台账自检通过：{len(rows)} 条轮子全部有分类+溯源")
        return 0

    LEDGER_MD.parent.mkdir(parents=True, exist_ok=True)
    LEDGER_MD.write_text(md, encoding="utf-8")
    _pub = sum(1 for r in rows if r["scope"] == "public")
    _ind = sum(1 for r in rows if r["scope"] == "industry")
    print(f"✅ 台账已生成：{LEDGER_MD}")
    print(f"   轮子 {len(rows)} 条（公共池 {_pub} / 行业包 {_ind}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
