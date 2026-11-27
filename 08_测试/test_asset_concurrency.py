# -*- coding: utf-8 -*-
"""
资产库并发写保护 · 守卫（阶段三新增）
=========================================

⭐ **背景（2026-11-27 实测踩坑 · 极隐蔽）**
   场景：入库脚本（ingest_batch）与回归套件（run_all）**同时**跑
   → 现象：
     ① 磁盘上 YAML 都在（126 个目录）
     ② 索引表 `workflow_assets` 只有 77 行
     ③ `store.list()` 只返回索引表 → **看起来"轮子全丢了"**
     ④ ⛔ 更阴的是：常驻服务（商家端 8945 / 中控 8950）持有旧连接
        → 它们 commit 时用旧快照 → **把新索引行挤掉**
        → 表现为「重建完立刻又掉回去」，反复无常

🧭 **根因（三层）**
   ① sqlite 事务**防不住应用层跨进程竞争** → 需要进程间锁
   ② WAL 模式下，长驻连接持有旧快照 → 需要 checkpoint + 重建
   ③ 资产文件与索引表**可能不一致** → 需要可重建机制

🛡️ **本守卫固化的三条防线**
   ① 写操作必须走 `asset_write_lock`（跨进程互斥）
   ② 索引表与磁盘目录数**必须一致**（防"看起来丢了"）
   ③ 提供 `rebuild_asset_index.py` 从磁盘重建索引（资产不丢）
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from workflow_registry import get_asset_store   # noqa: E402
from asset_lock import asset_write_lock, lock_status  # noqa: E402

WF_DIR = ROOT / "04_工作流" / "轮子"


def main() -> int:
    PASS, FAIL = [], []

    def check(name: str, cond: bool, detail: str = ""):
        if cond:
            PASS.append(name)
            print(f"  ✅ {name}")
        else:
            FAIL.append((name, detail))
            print(f"  ❌ {name}" + (f"  → {detail}" if detail else ""))

    print("\n── G41 资产库并发写保护 ──")

    # ① 写锁模块存在且可用
    try:
        st = lock_status()
        check("G41-1 资产写锁模块可用", isinstance(st, dict), str(st))
        check("G41-2 当前无残留锁", not st.get("locked"), str(st.get("holder")))
    except Exception as e:
        check("G41-1 资产写锁模块可用", False, str(e))

    # ② 写锁真的互斥（两个线程只能进一个）
    try:
        import threading
        _order = []
        _hold = threading.Event()

        def _worker(tag):
            with asset_write_lock(f"test_{tag}", timeout=30):
                _order.append(f"{tag}_in")
                _hold.wait(0.4)
                _order.append(f"{tag}_out")

        _t = threading.Thread(target=_worker, args=("A",))
        _t.start()
        import time
        time.sleep(0.15)
        _t2 = threading.Thread(target=_worker, args=("B",))
        _t2.start()
        time.sleep(0.15)
        _hold.set()
        _t.join(timeout=20)
        _t2.join(timeout=20)
        # ⛔ 互斥成功 → A_in A_out B_in B_out 或 B_in B_out A_in A_out
        _seq = "".join(x.split("_")[0] for x in _order)
        check("G41-3 ⛔ 写锁互斥（不并发进入）",
              _seq in ("AA BB".replace(" ", ""), "BBAA"), _seq)
    except Exception as e:
        check("G41-3 ⛔ 写锁互斥（不并发进入）", False, str(e))

    # ③ ⛔ 索引表与磁盘目录必须一致（防「看起来丢了」）
    try:
        store = get_asset_store()
        rows = store.list(limit=100000)
        db_ids = {r["id"] for r in rows}
        disk_ids = {p.name for p in WF_DIR.iterdir()
                    if p.is_dir() and (p / "workflow.yaml").exists()}
        missing = sorted(disk_ids - db_ids)
        orphan = sorted(db_ids - disk_ids)
        check("G41-4 ⛔ 索引表与磁盘资产一致（无缺失）",
              not missing, f"缺 {len(missing)}: {missing[:3]}")
        check("G41-5 ⛔ 无索引孤儿（DB 有磁盘无）",
              not orphan, f"孤儿 {len(orphan)}: {orphan[:3]}")
    except Exception as e:
        check("G41-4 ⛔ 索引表与磁盘资产一致（无缺失）", False, str(e))

    # ④ 重建脚本存在（资产丢了能救回来）
    check("G41-6 有索引重建脚本",
          (ROOT / "08_测试" / "rebuild_asset_index.py").exists())

    # ⑤ 写库脚本必须走锁
    for _f in ("ingest_batch.py", "localize_wheel_prompts.py",
               "localize_n8n_prompts.py", "backfill_provenance.py"):
        _p = ROOT / "08_测试" / _f
        if _p.exists():
            _src = _p.read_text(encoding="utf-8")
            check(f"G41-7 {_f} 走写锁", "asset_write_lock" in _src)

    print(f"\n{'=' * 64}")
    print(f"G41 守卫：通过 {len(PASS)}  失败 {len(FAIL)}")
    for _n, _d in FAIL:
        print(f"  ❌ {_n}" + (f"  → {_d}" if _d else ""))
    print("=" * 64)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
