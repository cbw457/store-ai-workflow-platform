# -*- coding: utf-8 -*-
"""
资产索引重建（磁盘 ↔ 索引表对齐）
====================================

⭐ **背景（2026-11-27 阶段三实测踩坑）**
   并发写库（入库 + 回归同时跑）→ sqlite 互相回滚
   → 表现：**磁盘上 YAML 都在，但索引表 `workflow_assets` 少了 47 行**
   → `store.list()` 只返回索引表 → 看起来"轮子没了"
   → ⛔ 但资产文件完好，只是索引缺失 → **可从磁盘重建，不用重抓**

🧭 **本脚本做什么**
   扫描 `04_工作流/轮子/*/workflow.yaml`
   → 逐条读回 → 重新 `_reindex` → 索引表与磁盘对齐
   ⛔ **不改任何资产内容**（只重建索引）

用法：
    python 08_测试/rebuild_asset_index.py            # 重建
    python 08_测试/rebuild_asset_index.py --check    # 只查差异
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from workflow_registry import get_asset_store   # noqa: E402
from asset_lock import asset_write_lock         # noqa: E402

WF_DIR = ROOT / "04_工作流" / "轮子"


def main() -> int:
    check_only = "--check" in sys.argv
    store = get_asset_store()
    disk_ids = sorted(p.name for p in WF_DIR.iterdir()
                      if p.is_dir() and (p / "workflow.yaml").exists())
    db_ids = {r["id"] for r in store.list(limit=100000)}
    missing = [x for x in disk_ids if x not in db_ids]
    orphan = [x for x in db_ids if x not in set(disk_ids)]

    print(f"磁盘 {len(disk_ids)} 个 ｜ 索引 {len(db_ids)} 行")
    print(f"缺索引 {len(missing)} 条 ｜ 索引孤儿 {len(orphan)} 条")
    if missing[:5]:
        print("  缺索引样本:", missing[:5])
    if orphan[:5]:
        print("  孤儿样本:", orphan[:5])

    if check_only:
        return 1 if missing else 0
    if not missing:
        print("✅ 索引已对齐，无需重建")
        return 0

    ok = 0
    fail = []
    with asset_write_lock("rebuild_index"):
        for aid in missing:
            wf = store.load(aid)
            if not wf:
                fail.append((aid, "读不出"))
                continue
            try:
                store._reindex(wf)
                ok += 1
            except Exception as e:
                fail.append((aid, str(e)[:60]))
    print(f"\n✅ 重建 {ok}/{len(missing)}")
    if fail:
        print(f"⛔ 失败 {len(fail)}：{fail[:5]}")
    # 复核
    after = {r["id"] for r in store.list(limit=100000)}
    _still = [x for x in missing if x not in after]
    print(f"复核：仍缺索引 {len(_still)} 条{_still[:5] if _still else ''}")
    return 1 if _still else 0


if __name__ == "__main__":
    sys.exit(main())
