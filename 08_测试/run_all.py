# -*- coding: utf-8 -*-
"""
一键跑全部测试
==============

⛔ 验收要求：所有测试可一键跑通，无跳过、无 ignore
→ 本脚本扫描 08_测试/ 下所有 test_*.py，逐个执行，汇总结果
→ 任何非 0 退出码 → 整体失败
→ 统计跳过的用例数（skip/unittest.skip/pytest.mark.skip）

用法：
    python 08_测试/run_all.py           # 全部
    python 08_测试/run_all.py -v        # 显示每个文件的输出
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# ⛔ 用当前解释器跑（避免"测试环境 != 生产环境"）
PY = sys.executable

#: 已知不需要单独跑的辅助脚本（不是测试）
SKIP_FILES = {
    "_api_test.py", "_billing_e2e.py", "_daily_ops_e2e.py",
    "_exe_e2e.py", "_free_channel_e2e.py",
    "installer_ui_probe.py", "probe_payload.py",
}


def count_skips(src: str) -> int:
    """统计源码里被跳过的用例数。"""
    n = 0
    n += len(re.findall(r"unittest\.skip", src))
    n += len(re.findall(r"@pytest\.mark\.skip", src))
    n += len(re.findall(r"@unittest\.skip", src))
    n += len(re.findall(r"pytest\.skip\(", src))
    n += len(re.findall(r"#\s*skip\s*[:：]", src, re.I))
    n += len(re.findall(r"@pytest\.mark\.xfail", src))
    return n


def extract_assertions(out: str) -> int:
    """从输出里提取通过的断言数。"""
    m = re.findall(r"通过\s*(\d+)\s*(?:/\s*(\d+)|失败\s*(\d+))", out)
    total = 0
    for a, b, c in m:
        if b:
            total += int(b)
        elif c:
            total += int(a)
    return total


def main() -> int:
    verbose = "-v" in sys.argv
    files = sorted(p for p in HERE.glob("test_*.py")
                   if p.name not in SKIP_FILES)
    if not files:
        print("没有找到测试文件")
        return 1

    print(f"{'=' * 66}")
    print(f"  一键跑全部测试 · {len(files)} 个文件")
    print(f"{'=' * 66}\n")

    total_assert = 0
    total_skip = 0
    failed_files = []
    t0 = time.time()

    for f in files:
        src = f.read_text(encoding="utf-8", errors="replace")
        skips = count_skips(src)
        total_skip += skips
        t1 = time.time()
        r = subprocess.run([PY, str(f)], capture_output=True, text=True,
                           timeout=600, cwd=str(HERE.parent),
                           encoding="utf-8", errors="replace")
        out = (r.stdout or "") + (r.stderr or "")
        dt = time.time() - t1
        n = extract_assertions(out)
        total_assert += n
        ok = (r.returncode == 0)
        if not ok:
            failed_files.append(f.name)
        flag = "✅" if ok else "❌"
        skip_tag = f" [跳过 {skips}]" if skips else ""
        print(f"  {flag} {f.name:<32} {n:>4} 断言  {dt:>5.1f}s{skip_tag}")
        if verbose and not ok:
            print("\n".join("      " + ln for ln in out.splitlines()[-15:]))

    print(f"\n{'=' * 66}")
    print(f"  断言总数 : {total_assert}")
    print(f"  跳过用例 : {total_skip}"
          + ("  ⛔ 有跳过！" if total_skip else "  （无跳过 ✅）"))
    print(f"  失败文件 : {len(failed_files)}"
          + (f" → {', '.join(failed_files)}" if failed_files else "  ✅"))
    print(f"  总耗时   : {time.time() - t0:.1f}s")
    print(f"{'=' * 66}")
    return 1 if failed_files else 0


if __name__ == "__main__":
    sys.exit(main())
