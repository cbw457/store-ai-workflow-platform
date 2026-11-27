# -*- coding: utf-8 -*-
"""
定位「哪个测试文件往真实轮子库里写残留」

⛔ 用途：**一次性排障工具**（不是回归用例）
   逐个跑测试文件 → 对比库快照 → 报告谁写了残留
"""
from __future__ import annotations

import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "07_知识库" / "workflow_assets.sqlite"


def snap() -> set[str]:
    con = sqlite3.connect(str(DB))
    ids = {r[0] for r in con.execute("SELECT id FROM workflow_assets")}
    con.close()
    return ids


def clean(ids) -> None:
    if not ids:
        return
    con = sqlite3.connect(str(DB))
    for i in ids:
        con.execute("DELETE FROM workflow_assets WHERE id=?", (i,))
    con.commit()
    con.close()


def main() -> int:
    base = snap()
    clean({i for i in base if i.startswith(("zz_", "scrape-"))})
    files = sorted((ROOT / "08_测试").glob("test_*.py"))
    print(f"{len(files)} 个测试文件", flush=True)
    for f in files:
        before = snap()
        t0 = time.time()
        try:
            subprocess.run([sys.executable, str(f)], cwd=str(ROOT),
                           capture_output=True, text=True, timeout=180,
                           encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            print(f"  ⏱ {f.name} 超时", flush=True)
        after = snap()
        new = after - before
        dt = time.time() - t0
        if new:
            print(f"  ⚠️ {f.name} ({dt:.0f}s) 写入残留 {len(new)}: "
                  f"{sorted(new)[:5]}", flush=True)
            clean(new)
        else:
            print(f"  ✅ {f.name} ({dt:.0f}s)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
