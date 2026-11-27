# -*- coding: utf-8 -*-
"""
清理占用指定端口的**指定项目**进程
===================================

⛔ **安全策略**（避免误杀）
  · 只杀同时满足三条的进程：
      ① 监听指定端口
      ② 命令行包含指定项目标识（本项目用 "09_中控后台"）
      ③ 是 python 进程
  · 打印每个将被杀的进程的命令行（**先看再杀**）
  · `--dry-run` 只看不杀

用法：
  python 清理端口进程.py --port 8950 --mark "09_中控后台"
  python 清理端口进程.py --port 8950 --mark "09_中控后台" --dry-run
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time

try:
    import psutil
except ImportError:
    psutil = None


def port_pids(port: int) -> set[int]:
    """⭐ 监听该端口的 PID 集合。"""
    out: set[int] = set()
    # ── Windows：用 netstat ──
    if os.name == "nt":
        try:
            # ⛔ netstat 输出是 **本地编码（GBK）**，不是 UTF-8
            #   → text=True 会抛 UnicodeDecodeError
            #   → 异常被吞 → 误判"端口无人监听" → **漏杀**
            #   → 2026-11-25 实测踩到
            r = subprocess.run(
                ["netstat", "-ano"], capture_output=True,
                timeout=20)
            raw = (r.stdout or b"").decode("gbk", errors="replace")
            for line in raw.splitlines():
                if f":{port}" not in line:
                    continue
                if "LISTENING" not in line:
                    continue
                parts = line.split()
                if len(parts) >= 5:
                    try:
                        out.add(int(parts[-1]))
                    except Exception:
                        continue
        except Exception:
            pass
        return out
    # ── 其他系统：psutil ──
    if psutil:
        try:
            for c in psutil.net_connections(kind="inet"):
                if c.laddr and c.laddr.port == port and c.status == "LISTEN":
                    if c.pid:
                        out.add(int(c.pid))
        except Exception:
            pass
    return out


def proc_info(pid: int) -> tuple[str, str]:
    """⭐ (进程名, 命令行)。"""
    if psutil:
        try:
            p = psutil.Process(pid)
            return p.name(), (p.cmdline() or [])
        except Exception:
            return "", []
    return "", []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--mark", default="", help="命令行必须包含的标识")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    pids = port_pids(args.port)
    if not pids:
        print(f"[cleanup] 端口 {args.port} 无监听进程")
        return 0

    targets = []
    for pid in sorted(pids):
        name, cmd = proc_info(pid)
        cmdline = cmd if isinstance(cmd, str) else " ".join(cmd or [])
        ok = ("python" in name.lower() or "python" in cmdline.lower())
        if args.mark:
            ok = ok and (args.mark in cmdline)
        print(f"[cleanup] PID {pid}  {name}  {cmdline[:110]}")
        if ok:
            targets.append(pid)
        else:
            print(f"           └─ 跳过（不符合匹配条件）")

    if not targets:
        print("[cleanup] 无符合条件的进程")
        return 0

    if args.dry_run:
        print(f"[cleanup] DRY-RUN：将会杀 {targets}")
        return 0

    for pid in targets:
        try:
            if psutil:
                psutil.Process(pid).kill()
            else:
                os.kill(pid, 9)
            print(f"[cleanup] 已杀 {pid}")
        except Exception as e:
            print(f"[cleanup] 杀 {pid} 失败：{e}")

    time.sleep(1.5)
    left = port_pids(args.port)
    if left:
        print(f"[cleanup] ⚠️ 端口 {args.port} 仍被占用：{left}")
        return 1
    print(f"[cleanup] ✅ 端口 {args.port} 已释放")
    return 0


if __name__ == "__main__":
    sys.exit(main())
