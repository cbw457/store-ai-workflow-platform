# -*- coding: utf-8 -*-
"""
存量轮子溯源补齐器（阶段三修法）
==================================

⭐ **背景**
   决策层要求「每条入库轮子保留原始 github 链接，url_kind 区分
   【整体来源】/【结构参考】」。
   但 `build_provenance()` 早期不写 url_kind → **所有转换器入库的社区轮子
   都缺 url_kind** → 守卫 G39-25 会挂。

🧭 **本脚本做存量补齐（幂等）**
   · 逐条读资产 YAML
   · 补 `provenance.url_kind`（按 type 推）
   · 补 `provenance.scope_note`（按 scope 推）
   · 写回并重新索引
   ⛔ **不改** 任何其他字段（节点/提示词/入参/边）

用法：
    python 08_测试/backfill_provenance.py            # 补齐并报告
    python 08_测试/backfill_provenance.py --check    # 只查不改
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from workflow_registry import get_asset_store   # noqa: E402
from asset_lock import asset_write_lock         # noqa: E402

SCOPE_NOTE = {
    "public": "【公共池】全商家可用",
    "industry": "【行业包】行业专属，锦上添花",
}


def main() -> int:
    check_only = "--check" in sys.argv
    store = get_asset_store()
    rows = store.list(limit=100000)
    fixed = []
    for r in rows:
        aid = r.get("id") or ""
        wf = store.load(aid)
        if not wf:
            continue
        prov = wf.get("provenance")
        if not isinstance(prov, dict):
            continue
        _t = str(prov.get("type") or "")
        _need = {}
        # ① url_kind
        if not prov.get("url_kind"):
            _need["url_kind"] = ("source" if _t == "community_import"
                                 else "structure_reference")
        # ② scope_note
        if not prov.get("scope_note"):
            _sc = prov.get("scope") or wf.get("scope") or "public"
            _need["scope_note"] = SCOPE_NOTE.get(_sc, "")
        if not _need:
            continue
        fixed.append((aid, dict(_need)))
        if check_only:
            continue
        prov.update(_need)
        wf["provenance"] = prov
        try:
            # ⛔ 跨进程写锁（2026-11-27 修 bug：与入库/回归并发 → 索引被挤掉）
            with asset_write_lock("backfill"):
                store.save(wf)
        except Exception as e:
            print(f"  ❌ {aid}: {e}")

    print(f"{'检查' if check_only else '补齐'}: {len(fixed)} 条需要处理")
    for aid, need in fixed[:30]:
        print(f"  {aid[:44]:46} → {need}")
    if len(fixed) > 30:
        print(f"  ... 还有 {len(fixed) - 30} 条")
    if not check_only and fixed:
        # 重新索引
        for aid, _ in fixed:
            wf = store.load(aid)
            if wf:
                try:
                    store._reindex(wf)
                except Exception:
                    pass
        print(f"\n✅ 已补齐 {len(fixed)} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
