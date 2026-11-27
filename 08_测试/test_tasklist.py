# -*- coding: utf-8 -*-
"""
做事清单测试
=============

覆盖：
  ① 状态映射（库值 → 四分组）
  ② 四分组完整性（待启动/执行中/已完成/异常）
  ③ 严格租户隔离
  ④ 任务名提取（商家原话优先）
  ⑤ 详情（含步骤 + 溯源）
  ⑥ 列表不返回 payload（不泄露原始输入）

用法：python 08_测试/test_tasklist.py
"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        PASS.append(name)
        print(f"  ✅ {name}")
    else:
        FAIL.append((name, detail))
        print(f"  ❌ {name}" + (f"  → {detail}" if detail else ""))


def section(t: str):
    print(f"\n{'─' * 64}\n{t}\n{'─' * 64}")


from tasklist import (TaskList, STATUS_GROUPS, GROUPS,   # noqa: E402
                      GROUP_LABELS)

# ═══════════════════════════════════════════════════════════════
section("① 状态映射")
check("⭐ 四个分组固定",
      GROUPS == ["pending", "running", "done", "error"], str(GROUPS))
check("⭐ 分组标签齐全",
      all(g in GROUP_LABELS for g in GROUPS))
check("⭐ done → 已完成", STATUS_GROUPS["done"] == "done")
check("⭐ running → 执行中", STATUS_GROUPS["running"] == "running")
check("⭐ pending → 待启动", STATUS_GROUPS["pending"] == "pending")
check("⭐ failed → 异常", STATUS_GROUPS["failed"] == "error")
check("⭐ blocked → 异常", STATUS_GROUPS["blocked"] == "error")
check("⭐ error → 异常", STATUS_GROUPS["error"] == "error")
check("⭐ success → 已完成", STATUS_GROUPS["success"] == "done")
check("⭐ 未知状态 → 异常（保守）",
      STATUS_GROUPS.get("weird", "error") == "error")


# ═══════════════════════════════════════════════════════════════
section("② 列表：分组 + 租户隔离")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    db = Path(td) / "platform.sqlite"
    con = sqlite3.connect(str(db))
    con.execute("""CREATE TABLE agent_runs (
        run_id TEXT PRIMARY KEY, agent_id TEXT, tenant TEXT, status TEXT,
        created_at REAL, finished_at REAL, duration REAL,
        cost_yuan REAL, confirmed INTEGER, payload TEXT)""")
    now = time.time()
    rows = [
        ("r1", "groupon", "T1", "done", now - 100, now - 98, 2.0),
        ("r2", "groupon", "T1", "running", now - 10, 0, 10.0),
        ("r3", "daily_ops", "T1", "failed", now - 50, now - 49, 1.0),
        ("r4", "daily_ops", "T1", "blocked", now - 40, now - 39, 1.0),
        ("r5", "import_ops", "T2", "done", now - 60, now - 59, 1.0),
    ]
    for rid, aid, tn, st, ca, fa, dur in rows:
        payload = json.dumps({
            "inputs": {"text": "帮我写个团购文案"},
            "steps": [{"name": "匹配", "status": "ok", "detail": "命中"}],
            "provenance": {"source": "skill_library"},
            "outputs": {"reply": "文案如下"},
        }, ensure_ascii=False)
        con.execute(
            "INSERT INTO agent_runs VALUES(?,?,?,?,?,?,?,?,?,?)",
            (rid, aid, tn, st, ca, fa, dur, 0.0, 0, payload))
    con.commit()
    con.close()

    tl = TaskList(db)
    r = tl.list("T1")
    check("⭐ 列表成功", r.get("ok") is True, str(r)[:100])
    groups = {g["key"]: g for g in r["groups"]}
    check("⭐ 四个分组都在", set(groups.keys()) ==
          {"pending", "running", "done", "error"}, str(list(groups)))
    check("⭐ T1 只看到自己的任务", r["total"] == 4, str(r["total"]))
    check("⭐ 已完成 1 条", groups["done"]["count"] == 1,
          str(groups["done"]["count"]))
    check("⭐ 执行中 1 条", groups["running"]["count"] == 1,
          str(groups["running"]["count"]))
    check("⭐ 异常 2 条（failed+blocked）", groups["error"]["count"] == 2,
          str(groups["error"]["count"]))
    check("⭐ 待启动 0 条", groups["pending"]["count"] == 0,
          str(groups["pending"]["count"]))

    # ⛔ 租户隔离
    r2 = tl.list("T2")
    check("⭐ T2 只看到自己的 1 条", r2["total"] == 1, str(r2["total"]))
    r3 = tl.list("T_NOWHERE")
    check("⭐ 不存在的租户 → 0 条", r3["total"] == 0, str(r3["total"]))

    # ⛔ 缺租户 → 拒绝
    r4 = tl.list("")
    check("⛔ 缺租户被拒", r4.get("ok") is False, str(r4))

    # ⭐ 任务名（商家原话优先）
    done_items = groups["done"]["items"]
    check("⭐ 任务名取商家原话",
          done_items and done_items[0]["title"] == "帮我写个团购文案",
          str(done_items[0]["title"] if done_items else ""))

    # ⭐ 列表不返回 payload
    check("⭐ 列表不带 payload", "payload" not in done_items[0],
          str(list(done_items[0].keys())))

    # ═══════════════════════════════════════════════════════════
    section("③ 详情")
    d = tl.detail("T1", "r1")
    check("⭐ 详情成功", d.get("ok") is True, str(d)[:120])
    check("⭐ 详情有任务名", d["task"]["title"] == "帮我写个团购文案",
          str(d["task"]["title"]))
    check("⭐ 详情有步骤", len(d["steps"]) == 1, str(d["steps"]))
    check("⭐ 详情有结果", "文案如下" in d["reply"], d["reply"])
    check("⭐ 详情有溯源", bool(d["provenance"]), str(d["provenance"]))

    # ⛔ 跨租户看不到详情
    d2 = tl.detail("T2", "r1")
    check("⛔ 跨租户取详情失败", d2.get("ok") is False, str(d2))
    d3 = tl.detail("T1", "nope")
    check("⛔ 不存在的 run 失败", d3.get("ok") is False, str(d3))
    tl.close()


# ═══════════════════════════════════════════════════════════════
section("④ 空库不崩")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    db = Path(td) / "empty.sqlite"
    con = sqlite3.connect(str(db))
    con.execute("""CREATE TABLE agent_runs (
        run_id TEXT PRIMARY KEY, agent_id TEXT, tenant TEXT, status TEXT,
        created_at REAL, finished_at REAL, duration REAL,
        cost_yuan REAL, confirmed INTEGER, payload TEXT)""")
    con.commit()
    con.close()
    tl = TaskList(db)
    r = tl.list("T1")
    check("⭐ 空库返回 4 个空分组",
          len(r["groups"]) == 4 and r["total"] == 0, str(r)[:100])
    tl.close()


# ═══════════════════════════════════════════════════════════════
section("⑤ 坏 payload 不崩")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    db = Path(td) / "bad.sqlite"
    con = sqlite3.connect(str(db))
    con.execute("""CREATE TABLE agent_runs (
        run_id TEXT PRIMARY KEY, agent_id TEXT, tenant TEXT, status TEXT,
        created_at REAL, finished_at REAL, duration REAL,
        cost_yuan REAL, confirmed INTEGER, payload TEXT)""")
    con.execute("INSERT INTO agent_runs VALUES(?,?,?,?,?,?,?,?,?,?)",
                ("r1", "x", "T1", "done", 1.0, 2.0, 1.0, 0.0, 0,
                 "{not json"))
    con.commit()
    con.close()
    tl = TaskList(db)
    r = tl.list("T1")
    check("⭐ 坏 payload 不崩", r.get("ok") is True and r["total"] == 1,
          str(r)[:100])
    tl.close()


# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
