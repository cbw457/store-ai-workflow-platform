# -*- coding: utf-8 -*-
"""
轮子去重清理器（阶段三）
==========================

⭐ **为什么需要**
   社区仓库里同一个工作流常有多个副本：
     · `标题党创作.yml` 与 `标题党创作_1.yml`（同内容不同名）
     · 中文源与首批社区源**重叠**（都叫「标题党创作」「春联生成器」）
   → 商家端会看到一堆同名轮子 → **基础工具箱变得不可用**

🧭 **去重规则（保守，不误删）**
   ① 同名组 → **留节点最多的**（功能最全）
   ② 与**非中文前缀**轮子同名 → 保留中文轮子（中文名对商家更友好），
      删掉旧的英文 id 版本
   ③ ⛔ 只删**社区导入**的重复项，**预制轮子（42 套规格）一个都不动**

用法：
    python 08_测试/dedupe_wheels.py            # 只出清单
    python 08_测试/dedupe_wheels.py --apply    # 执行删除
"""

from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from workflow_registry import get_asset_store   # noqa: E402
from asset_lock import asset_write_lock         # noqa: E402


def main() -> int:
    apply = "--apply" in sys.argv
    store = get_asset_store()
    rows = store.list(limit=100000)

    # 只处理社区导入（⛔ 预制轮子不动）
    comm = [r for r in rows if r.get("prov_type") == "community_import"]
    info = {}
    for r in comm:
        wf = store.load(r.get("id") or "") or {}
        info[r["id"]] = {
            "name": str(wf.get("name") or ""),
            "nodes": len(wf.get("nodes") or []),
            "slots": len(wf.get("slots") or []),
            "cn": r["id"].startswith("dify_cn_"),
        }

    # ① 同名组
    byname = defaultdict(list)
    for aid, d in info.items():
        if d["name"]:
            byname[d["name"]].append(aid)

    to_delete = []
    for name, ids in byname.items():
        if len(ids) < 2:
            continue
        # 留节点最多的（并列时优先中文 id，其次 id 字典序）
        ids_sorted = sorted(
            ids, key=lambda x: (-info[x]["nodes"], not info[x]["cn"], x))
        keep = ids_sorted[0]
        for aid in ids_sorted[1:]:
            to_delete.append((aid, name, keep))

    print(f"同名重复组 {len([1 for v in byname.values() if len(v) > 1])} 个"
          f" → 待删 {len(to_delete)} 条")
    for aid, name, keep in to_delete[:30]:
        print(f"  {aid:24} 「{name[:24]}」→ 保留 {keep}")

    if not apply:
        print("\n（未执行；加 --apply 才删除）")
        return 0

    ok = 0
    with asset_write_lock("dedupe"):
        for aid, name, keep in to_delete:
            try:
                if store.delete(aid):
                    ok += 1
            except Exception as e:
                print(f"  ❌ {aid}: {e}")
    print(f"\n✅ 删除 {ok}/{len(to_delete)}")

    # 复核
    after = {r["id"] for r in store.list(limit=100000)}
    _still = [a for a, _, _ in to_delete if a in after]
    print(f"复核：仍存在 {len(_still)} 条")
    return 1 if _still else 0


if __name__ == "__main__":
    sys.exit(main())
