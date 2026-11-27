# -*- coding: utf-8 -*-
"""
采集轮子人工审核上架（阶段三 · 强制人工审核闸）
===================================================

⭐ **需求依据（2026-11-27 决策层裁决）**
   「自动抓取→转换器+守卫预检→生成待复核清单，
     **必须人工审核通过才上架，禁止自动上架**」

🧭 **本脚本是「人工审核闸」的实现**
   ⛔ `ingest_batch.py` 抓到轮子 → 直接 `set_status(listed)` = **自动上架**
      → 违反裁决 + 违反 G42-4 守卫
   ✅ 正确流程：
      ① 入库时 → `status = pending`（待复核，不进商家可用库）
      ② 本脚本生成**待复核清单**（Markdown，人可读）
      ③ 人工看完清单 → 跑 `--approve <id...>` 或 `--approve-all`
      ④ 被批准的轮子才 `set_status(listed)`

🛡️ **安全设计**
   · 默认只生成清单，**不改状态**
   · `--approve` 必须显式给 id
   · `--approve-all` 需要二次确认（打印清单后等 yes）
   · 归档判定仍走 `gen_archive_review.py`（技术绑定/教程文章直接归档）

用法：
    python 08_测试/review_harvested.py              # 生成待复核清单
    python 08_测试/review_harvested.py --approve id1 id2
    python 08_测试/review_harvested.py --approve-all
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))
sys.path.insert(0, str(ROOT / "08_测试"))

from workflow_registry import (get_asset_store, STATUS_LISTED,  # noqa: E402
                               STATUS_OFFLINE, STATUS_PENDING)
from asset_lock import asset_write_lock    # noqa: E402

#: ⭐ **采集来源标识**（命中这些 source 的轮子必须人工审核）
HARVEST_SOURCES = (
    "ScraperNode", "ritik-prog", "dzh-gitcode", "wwwzhouhui",
    "svcvit", "BannyLon", "riccardomrad", "creativetimofficial",
    "LudwigGerdes", "felix-sattler",
)


def is_harvested(wf: dict) -> bool:
    src = str((wf.get("provenance") or {}).get("source") or "")
    return any(s in src for s in HARVEST_SOURCES)


def main() -> int:
    store = get_asset_store()
    rows = store.list(limit=100000)

    # 找所有采集来源且处于「待复核」状态的轮子
    pending = []
    for r in rows:
        wf = store.load(r.get("id") or "") or {}
        if not is_harvested(wf):
            continue
        pending.append((r, wf))

    # 已经是上架态的采集轮子 = **绕过人工审核**
    bypassed = [(r, w) for r, w in pending if r.get("status") == STATUS_LISTED]
    to_review = [(r, w) for r, w in pending if r.get("status") == STATUS_PENDING]

    print(f"采集来源轮子 {len(pending)} 个")
    print(f"  待复核(pending) {len(to_review)}")
    print(f"  已上架(listed) {len(bypassed)} ← 这些是**未经人工审核**直接上架的")

    if "--approve" in sys.argv:
        args = sys.argv[sys.argv.index("--approve") + 1:]
        args = [a for a in args if not a.startswith("--")]
        if not args:
            print("❌ --approve 需要给轮子 id")
            return 1
        ok = 0
        with asset_write_lock("approve_harvest"):
            for aid in args:
                wf = store.load(aid)
                if not wf or not is_harvested(wf):
                    print(f"  ⚠️ {aid} 不是待审核的采集轮子，跳过")
                    continue
                res = store.set_status(aid, STATUS_LISTED)
                if res.get("ok"):
                    ok += 1
                    print(f"  ✅ {aid} → 上架")
                else:
                    print(f"  ❌ {aid}: {res.get('error')}")
        print(f"\n上架 {ok}/{len(args)}")
        return 0

    if "--approve-all" in sys.argv:
        if not to_review:
            print("✅ 没有待复核的轮子")
            return 0
        print(f"\n即将上架 {len(to_review)} 个待复核轮子：")
        for r, w in to_review[:20]:
            print(f"  {r['id'][:30]:32} {str(w.get('name'))[:40]}")
        if len(to_review) > 20:
            print(f"  … 还有 {len(to_review)-20} 个")
        ans = input("确认全部上架？输入 yes 继续: ").strip().lower()
        if ans != "yes":
            print("已取消")
            return 1
        ok = 0
        with asset_write_lock("approve_all_harvest"):
            for r, w in to_review:
                if store.set_status(r["id"], STATUS_LISTED).get("ok"):
                    ok += 1
        print(f"✅ 上架 {ok}/{len(to_review)}")
        return 0

    # ── 默认：生成待复核清单 ──
    lines = ["# 采集轮子待复核清单（人工审核闸）", "",
             f"> 生成时间 {__import__('datetime').datetime.now():%Y-%m-%d %H:%M}",
             f"> 待复核 {len(to_review)} 个 ｜ 未经审核直接上架 {len(bypassed)} 个", "",
             "---", "", "## 一、待复核（人工看过后 `--approve <id>`）", "",
             "| id | 名称 | 节点 | LLM | 入参 | 来源 |", "|---|---|---|---|---|---|"]
    for r, w in to_review:
        lines.append(
            f"| `{r['id']}` | {str(w.get('name'))[:36]} | "
            f"{len(w.get('nodes') or [])} | "
            f"{len([n for n in (w.get('nodes') or []) if n.get('type')=='llm'])} | "
            f"{len(w.get('slots') or [])} | "
            f"{str((w.get('provenance') or {}).get('source'))[:34]} |")
    if bypassed:
        lines += ["", "## 二、⚠️ 未经人工审核直接上架（需处理）", "",
                  "| id | 名称 |", "|---|---|"]
        for r, w in bypassed:
            lines.append(f"| `{r['id']}` | {str(w.get('name'))[:40]} |")
    out = ROOT / "00_架构设计" / "采集轮子待复核清单.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n✅ 待复核清单已生成：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
