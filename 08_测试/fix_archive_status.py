# -*- coding: utf-8 -*-
"""
归档状态修复器（阶段三）
==========================

⭐ **背景（2026-11-27 实测踩坑）**
   `gen_archive_review.py` 的 KEEP_HINTS 列表**定义了但没被使用**
   → 中文源里「翻译 / 生图 / 润色 / 摘要 / 标题 / 文案」整类被判归档
   → 实测**误伤 85 条**（其中 78 条是中文源的业务能力轮子）

🧭 **本脚本做什么**
   ① `--restore` 把「当前 offline 但**新判据下应保留**」的轮子恢复上架
   ② 只处理**社区导入**轮子；⛔ 预制轮子（66 套规格）一个都不动
   ③ 用最新 `gen_archive_review.review()` 判定，不硬编码名单

用法：
    python 08_测试/fix_archive_status.py --restore
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))
sys.path.insert(0, str(ROOT / "08_测试"))

from workflow_registry import get_asset_store, STATUS_LISTED, STATUS_OFFLINE  # noqa: E402
from asset_lock import asset_write_lock   # noqa: E402
from gen_archive_review import review     # noqa: E402


def main() -> int:
    restore = "--restore" in sys.argv
    if not restore:
        print("用法：python 08_测试/fix_archive_status.py --restore")
        return 1
    store = get_asset_store()
    rows = store.list(limit=100000)
    comm = [r for r in rows if r.get("prov_type") == "community_import"]
    print(f"社区轮子 {len(comm)} 条，按最新判据重评…")
    verdicts = review(comm, store)
    _by = {v["id"]: v for v in verdicts}

    # 当前 offline 但新判据说保留 → 恢复
    restore_ids = []
    for r in comm:
        if r.get("status") != STATUS_OFFLINE:
            continue
        v = _by.get(r["id"]) or {}
        if v.get("verdict") == "keep":
            restore_ids.append(r["id"])

    # 新判据说归档但当前 listed → 下架
    archive_ids = []
    for r in comm:
        if r.get("status") == STATUS_OFFLINE:
            continue
        v = _by.get(r["id"]) or {}
        if v.get("verdict") == "archive":
            archive_ids.append(r["id"])

    print(f"→ 需恢复上架 {len(restore_ids)} 条")
    print(f"→ 需下架归档 {len(archive_ids)} 条")

    if not restore_ids and not archive_ids:
        print("✅ 状态已正确，无需调整")
        return 0

    ok_r = ok_a = 0
    with asset_write_lock("fix_archive"):
        for aid in restore_ids:
            try:
                if store.set_status(aid, STATUS_LISTED).get("ok"):
                    ok_r += 1
            except Exception as e:
                print(f"  ❌ 恢复 {aid}: {e}")
        for aid in archive_ids:
            try:
                if store.set_status(aid, STATUS_OFFLINE).get("ok"):
                    ok_a += 1
            except Exception as e:
                print(f"  ❌ 归档 {aid}: {e}")
    print(f"\n✅ 恢复 {ok_r}/{len(restore_ids)} ｜ 归档 {ok_a}/{len(archive_ids)}")

    after = store.list(limit=100000)
    st = {}
    for r in after:
        st[r.get("status")] = st.get(r.get("status"), 0) + 1
    print(f"复核 库内 {len(after)} 条：{st}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
