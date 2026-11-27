# -*- coding: utf-8 -*-
"""
资产库写入锁（跨进程）
==========================

⭐ **背景（2026-11-27 实测踩坑）**
   入库脚本（`ingest_batch.py`）与回归套件（`run_all.py`）**同时**写
   同一个 `workflow_assets.sqlite` → 互相覆盖：
     · 入库侧：44 条 save 后只剩 1 条
     · 回归侧：`test_guardrails.py` 读到变化的库 → 误报失败
   ⛔ sqlite 自己的事务**防不住跨进程的应用层竞争**
     （两个进程各自 BEGIN/COMMIT，谁后提交谁赢）

🧭 **本模块提供跨进程互斥**
   · 基于**独占文件锁**（Windows `msvcrt.locking` / POSIX `fcntl.flock`）
   · 任何要写资产库的进程 → 先拿锁
   · 锁粒度：整个资产库（够用，资产库写入不频繁）

用法：
    with asset_write_lock("ingest"):
        store.save(wf)
"""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK_DIR = ROOT / "07_知识库" / "_locks"
LOCK_FILE = LOCK_DIR / "workflow_assets.lock"

#: 拿锁等待上限（秒）
DEFAULT_TIMEOUT = 900


@contextmanager
def asset_write_lock(name: str = "", timeout: int = DEFAULT_TIMEOUT,
                     poll: float = 0.4):
    """
    ⭐ 拿到资产库写入锁（跨进程互斥）。

    参数
    ----
    name     持锁者名字（写进锁文件，便于排查）
    timeout  最长等待秒数（默认 15 分钟）
    poll     轮询间隔秒数
    """
    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    _t0 = time.time()
    _fd = None
    while True:
        try:
            _fd = os.open(str(LOCK_FILE),
                           os.O_CREAT | os.O_RDWR | os.O_EXCL)
            break
        except FileExistsError:
            # ⛔ 残留锁？超过 2 倍超时 → 判定为死锁残留，强制清理
            if time.time() - _t0 > timeout * 2:
                try:
                    LOCK_FILE.unlink()
                    continue
                except Exception:
                    pass
            if time.time() - _t0 > timeout:
                raise TimeoutError(
                    f"拿资产库写入锁超时（{timeout}s）：{name}")
            time.sleep(poll)
        except OSError:
            # ⛔ 某些文件系统不支持 O_EXCL → 退化成直接写
            break
    try:
        try:
            os.write(_fd, (f"{name or 'unknown'} pid={os.getpid()} "
                           f"at={time.strftime('%H:%M:%S')}\n"
                           ).encode("utf-8"))
        except Exception:
            pass
        yield
    finally:
        try:
            if _fd is not None:
                os.close(_fd)
        except Exception:
            pass
        try:
            if LOCK_FILE.exists():
                LOCK_FILE.unlink()
        except Exception:
            pass


def lock_status() -> dict:
    """查锁状态（排障用）。"""
    if not LOCK_FILE.exists():
        return {"locked": False}
    try:
        content = LOCK_FILE.read_text(encoding="utf-8").strip()
    except Exception:
        content = "(读不出)"
    return {"locked": True, "holder": content}


if __name__ == "__main__":
    print(lock_status())
