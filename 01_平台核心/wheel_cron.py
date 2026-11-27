# -*- coding: utf-8 -*-
"""
轮子 cron 独立调度器（2026-11-26 阶段四）
==========================================

⭐ **⑥ 规则的核心实现：待机阶段零 LLM token**

  调度器**只存任务定义**（cron 表达式 + 节点 + 参数 + 租户）
  → 待机时**不调用任何模型**、不跑任何节点
  → 到点才取出任务执行 → 那时才产生 token 消耗

⛔ **绝不把 cron 节点在链路里同步等待**
  → 链路遇到 cron 节点 → 登记任务 → **立即返回**
  → 这样长链路不会因为定时逻辑卡住

⛔ **租户隔离**
  → 每个任务带 tenant
  → 调度器**串行**执行（不并发）→ 避免跨租户竞态

⭐ **任务持久化**
  → 存 sqlite（`wheel_cron_jobs`）
  → 服务重启不丢任务
  → ⚠️ 重启后按 cron 表达式重新计算下次触发时间（不补跑错过的）
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "07_知识库" / "wheel_cron.sqlite"

DDL = """
CREATE TABLE IF NOT EXISTS wheel_cron_jobs (
    job_id      TEXT PRIMARY KEY,
    name        TEXT NOT NULL DEFAULT '',
    cron        TEXT NOT NULL,
    timezone    TEXT NOT NULL DEFAULT 'Asia/Shanghai',
    asset_id    TEXT NOT NULL DEFAULT '',
    node_id     TEXT NOT NULL DEFAULT '',
    tenant      TEXT NOT NULL DEFAULT '',
    payload     TEXT NOT NULL DEFAULT '{}',
    enabled     INTEGER NOT NULL DEFAULT 1,
    created_at  REAL NOT NULL DEFAULT 0,
    last_run    REAL NOT NULL DEFAULT 0,
    next_run    REAL NOT NULL DEFAULT 0,
    run_count   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_wcj_enabled ON wheel_cron_jobs(enabled, next_run);
"""


# ═════════════════════════════════════════════════════════════════════
#  cron 表达式解析（5 段：分 时 日 月 周）
# ═════════════════════════════════════════════════════════════════════
def parse_cron(expr: str) -> dict:
    """
    ⭐ **解析 5 段 cron** → 各字段的可取值集合

    支持：`*` / `a-b` / `a-b/c` / `a,b,c` / `数字`
    ⛔ 不支持秒级（平台调度精度=分钟）
    """
    parts = [p.strip() for p in (expr or "").split()]
    if len(parts) != 5:
        raise ValueError(f"cron 表达式必须是 5 段：{expr!r}")
    fields = []
    bounds = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 6)]
    for i, (p, (lo, hi)) in enumerate(zip(parts, bounds)):
        vals: set[int] = set()
        for chunk in p.split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            step = 1
            if "/" in chunk:
                chunk, st = chunk.split("/", 1)
                try:
                    step = max(1, int(st))
                except ValueError:
                    raise ValueError(f"cron 步长非法：{chunk!r}")
            if chunk == "*":
                start, end = lo, hi
            elif "-" in chunk:
                a, b = chunk.split("-", 1)
                try:
                    start, end = int(a), int(b)
                except ValueError:
                    raise ValueError(f"cron 区间非法：{chunk!r}")
            else:
                try:
                    start = int(chunk)
                except ValueError:
                    raise ValueError(f"cron 数值非法：{chunk!r}")
                end = hi if step > 1 else start
            if start < lo or end > hi or start > end:
                raise ValueError(f"cron 超出范围：{chunk!r}（应 {lo}-{hi}）")
            vals.update(range(start, end + 1, step))
        fields.append(vals)
    return {
        "minute": fields[0], "hour": fields[1], "day": fields[2],
        "month": fields[3], "weekday": fields[4],
    }


def next_fire_time(expr: str, after: float | None = None,
                   tz_offset_min: int = 480) -> float:
    """
    ⭐ **算下一次触发时间**（本地时间，Asia/Shanghai = UTC+8）

    ⛔ 逐分钟向前扫（最多 366 天）
    ⛔ **不补跑**错过的时刻（重启后不会突然执行一堆）
    """
    f = parse_cron(expr)
    now = time.time() if after is None else after
    # 本地时间戳
    local = now + tz_offset_min * 60
    # 对齐到分钟
    local = int(local // 60) * 60
    for _ in range(366 * 24 * 60):
        local += 60
        lt = time.gmtime(local)   # local 已是「本地秒」的 UTC 表示
        minute = lt.tm_min
        hour = lt.tm_hour
        day = lt.tm_mday
        month = lt.tm_mon
        wd = (lt.tm_wday + 1) % 7     # cron: 0=周日
        if (minute in f["minute"] and hour in f["hour"]
                and day in f["day"] and month in f["month"]
                and wd in f["weekday"]):
            return local - tz_offset_min * 60
    raise ValueError(f"cron 表达式永不会触发：{expr!r}")


# ═════════════════════════════════════════════════════════════════════
#  调度器
# ═════════════════════════════════════════════════════════════════════
class CronScheduler:
    """
    ⭐ **独立 cron 调度器**

    ⛔ **待机零 token**：只有到点才执行
    ⛔ **串行执行**：不并发（跨租户安全）
    """

    def __init__(self, db_path: Path | None = None, runner_fn=None):
        self.db_path = Path(db_path) if db_path else DB_PATH
        self._local = threading.local()
        self._lock = threading.RLock()
        self._runner_fn = runner_fn
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._init()

    def _c(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(self.db_path), timeout=10,
                                  check_same_thread=False)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA journal_mode=WAL")
            self._local.con = con
        return con

    def _init(self):
        con = self._c()
        con.executescript(DDL)
        con.commit()

    # ── 登记 ──
    def register(self, *, name: str, cron: str, timezone: str = "Asia/Shanghai",
                 asset_id: str = "", node_id: str = "", tenant: str = "",
                 payload: dict | None = None) -> dict:
        """
        ⭐ **登记一个定时任务**

        ⛔ **只存定义，不执行**（⑥ 规则）
        ⛔⭐ **幂等**（2026-11-26 实测踩到）：
           同一轮子的同一节点，**重复执行会重复登记** →
           → 每跑一次就多一个定时任务 → 到点会重复跑 N 次
           → 修法：同 (tenant, asset_id, node_id) 已存在 → **更新**而非新增
        """
        # ⛔ 表达式非法 → 直接抛（不静默接受）
        parse_cron(cron)
        # ⛔ 幂等：同租户 + 同轮子 + 同节点 → 更新已有任务
        if asset_id and node_id:
            con0 = self._c()
            row0 = con0.execute(
                "SELECT job_id FROM wheel_cron_jobs "
                "WHERE tenant=? AND asset_id=? AND node_id=? "
                "ORDER BY created_at DESC LIMIT 1",
                (tenant, asset_id, node_id)).fetchone()
            if row0:
                job_id = row0["job_id"]
                now0 = time.time()
                con0.execute(
                    "UPDATE wheel_cron_jobs SET name=?, cron=?, timezone=?, "
                    "payload=?, enabled=1, next_run=? WHERE job_id=?",
                    (name, cron, timezone,
                     json.dumps(payload or {}, ensure_ascii=False),
                     next_fire_time(cron, now0), job_id))
                con0.commit()
                return {"job_id": job_id, "name": name, "cron": cron,
                        "timezone": timezone, "updated": True,
                        "next_run": next_fire_time(cron, now0),
                        "tenant": tenant, "asset_id": asset_id}
        job_id = f"wcj_{int(time.time() * 1000000)}"
        now = time.time()
        nxt = next_fire_time(cron, now)
        con = self._c()
        con.execute(
            "INSERT INTO wheel_cron_jobs (job_id,name,cron,timezone,asset_id,"
            "node_id,tenant,payload,enabled,created_at,next_run) "
            "VALUES (?,?,?,?,?,?,?,?,1,?,?)",
            (job_id, name, cron, timezone, asset_id, node_id, tenant,
             json.dumps(payload or {}, ensure_ascii=False), now, nxt))
        con.commit()
        return {"job_id": job_id, "name": name, "cron": cron,
                "timezone": timezone, "next_run": nxt,
                "tenant": tenant, "asset_id": asset_id}

    def unregister(self, job_id: str) -> bool:
        con = self._c()
        cur = con.execute("DELETE FROM wheel_cron_jobs WHERE job_id=?",
                           (job_id,))
        con.commit()
        return cur.rowcount > 0

    def disable(self, job_id: str) -> bool:
        con = self._c()
        cur = con.execute("UPDATE wheel_cron_jobs SET enabled=0 WHERE job_id=?",
                           (job_id,))
        con.commit()
        return cur.rowcount > 0

    def list_jobs(self, tenant: str = "", enabled_only: bool = False) -> list[dict]:
        q = "SELECT * FROM wheel_cron_jobs"
        args: list = []
        if tenant:
            q += " WHERE tenant=?"
            args.append(tenant)
        elif enabled_only:
            q += " WHERE enabled=1"
        q += " ORDER BY next_run"
        rows = self._c().execute(q, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["payload"] = _safe_json(d.get("payload"))
            out.append(d)
        return out

    # ── 执行 ──
    def due_jobs(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        rows = self._c().execute(
            "SELECT * FROM wheel_cron_jobs WHERE enabled=1 AND next_run<=? "
            "ORDER BY next_run", (now,)).fetchall()
        return [dict(r) for r in rows]

    def tick(self, now: float | None = None) -> list[dict]:
        """
        ⭐ **执行到期任务**（一次 tick）

        ⛔ **串行**执行
        ⛔ 失败不影响其它任务
        """
        now = time.time() if now is None else now
        results = []
        for job in self.due_jobs(now):
            out = {"job_id": job.get("job_id"), "ok": False}
            try:
                out["run"] = self._execute(job)
                out["ok"] = True
            except Exception as e:
                out["error"] = f"{type(e).__name__}: {e}"
            # 更新下次触发时间
            try:
                nxt = next_fire_time(job.get("cron") or "", now)
                self._c().execute(
                    "UPDATE wheel_cron_jobs SET last_run=?, next_run=?, "
                    "run_count=run_count+1 WHERE job_id=?",
                    (now, nxt, job.get("job_id")))
                self._c().commit()
            except Exception:
                pass
            results.append(out)
        return results

    def _execute(self, job: dict) -> dict:
        """
        ⭐ **真正执行一个定时任务**

        ⛔ **这里才产生 LLM token**（待机时不会）
        """
        asset_id = str(job.get("asset_id") or "")
        node_id = str(job.get("node_id") or "")
        payload = job.get("payload")
        if isinstance(payload, str):
            payload = _safe_json(payload)
        payload = payload or {}
        inputs = payload.get("inputs") or {}
        tenant = str(job.get("tenant") or "")
        if not asset_id:
            return {"skipped": True, "reason": "无关联轮子"}
        from wheel_runner import run_wheel
        res = run_wheel(asset_id, inputs, tenant=tenant,
                        session_id=f"cron:{job.get('job_id')}")
        return {"status": res.status, "reply": res.reply[:500],
                "warnings": res.warnings[:5], "errors": res.errors[:5],
                "node_id": node_id}

    # ── 后台线程 ──
    def start(self, interval: int = 30) -> bool:
        """启动后台调度线程（每 interval 秒 tick 一次）。"""
        if self._thread and self._thread.is_alive():
            return False
        self._stop.clear()

        def _loop():
            while not self._stop.is_set():
                try:
                    self.tick()
                except Exception:
                    pass
                self._stop.wait(interval)

        self._thread = threading.Thread(target=_loop, daemon=True,
                                        name="wheel-cron")
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)


def _safe_json(s) -> dict:
    try:
        v = json.loads(s) if isinstance(s, str) else (s or {})
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


# ═════════════════════════════════════════════════════════════════════
#  单例
# ═════════════════════════════════════════════════════════════════════
_SCHED: CronScheduler | None = None
_SCHED_LOCK = threading.Lock()


def get_cron_scheduler() -> CronScheduler:
    global _SCHED
    if _SCHED is None:
        with _SCHED_LOCK:
            if _SCHED is None:
                _SCHED = CronScheduler()
    return _SCHED
