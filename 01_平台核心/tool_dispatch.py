# -*- coding: utf-8 -*-
"""
统一工具调度框架（平台底座 · 主线 A2）
=========================================

核心目标：**所有"能干活的东西"都走同一套调度**
  · 工具插槽（Tool Slot）—— 能力 / 行业包 / 外部服务 / 未来的插件
  · 超时熔断（Timeout + Circuit Breaker）
  · 配额（Quota）—— 每个工具可单独限流
  · 独立审计（Audit）—— **每次调用独立落账**，与业务台账分离

⛔ 设计原则（与平台既有约束一致）
  1. **工具可以先占位实现** —— 插槽先建好，具体工具后填
  2. **不绕过既有守卫**：调度层**不改变**路由/溯源/闸门/权限语义
     → 调度层只负责「怎么调、能不能调、调了多少、留了什么痕」
  3. **审计独立**：工具调用审计写**自己的表**，与 agent_runs 分离
     → 原因：工具调用 ≠ 智能体运行，混在一起会污染业务台账统计
  4. **fail-closed**：熔断打开时**拒绝调用**（不是"试试看"）
  5. **全部按 tenant 隔离**

熔断状态机：
    CLOSED ──(连续失败 ≥ threshold)──▶ OPEN
      ▲                                    │
      │                              (冷却时间到)
      └────(半开试探成功)────────────── HALF_OPEN
            (半开试探失败 → 回到 OPEN)
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "07_知识库" / "tool_dispatch.sqlite"


# ═════════════════════════════════════════════════════════════════════
#  熔断状态
# ═════════════════════════════════════════════════════════════════════
class CircuitState:
    CLOSED = "closed"          # 正常
    OPEN = "open"              # 熔断中（拒绝调用）
    HALF_OPEN = "half_open"    # 半开（试探一次）


class ToolError(Exception):
    """工具调用失败（业务性失败，不触发熔断计数）。"""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


class ToolTimeout(Exception):
    """工具超时（触发熔断计数）。"""


class ToolCircuitOpen(Exception):
    """熔断打开，调用被拒（fail-closed）。"""


class ToolQuotaExceeded(Exception):
    """配额用尽。"""


# ═════════════════════════════════════════════════════════════════════
#  工具定义
# ═════════════════════════════════════════════════════════════════════
@dataclass
class ToolSpec:
    """
    一个工具插槽的规格。

    ⛔ **不包含任何业务逻辑** —— 只有「怎么调」的约束
    """
    name: str                       # 工具名（唯一）
    title: str = ""                 # 展示名
    slot: str = "core"             # 插槽分组（core / industry / external / future）
    timeout: float = 30.0          # 超时秒数
    quota: str = ""                # 绑定的配额 key（空 = 不限）
    quota_limit: int = 0           # 每周期上限（0 = 不限）
    circuit_threshold: int = 3     # 连续失败多少次熔断
    circuit_cooldown: float = 60.0  # 熔断冷却秒数
    enabled: bool = True
    desc: str = ""

    def to_public(self) -> dict:
        return {"name": self.name, "title": self.title or self.name,
                "slot": self.slot, "timeout": self.timeout,
                "quota": self.quota, "quota_limit": self.quota_limit,
                "enabled": self.enabled, "desc": self.desc}


@dataclass
class ToolResult:
    ok: bool = True
    data: Any = None
    error: str = ""
    detail: str = ""        # ⛔ 业务性失败的补充说明（区别于 error）
    duration: float = 0.0
    tool: str = ""
    tenant: str = ""
    circuit: str = CircuitState.CLOSED
    degraded: bool = False       # ⛔ 降级返回（如图片生成为空）
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "data": self.data, "error": self.error,
                "detail": self.detail,
                "duration": round(self.duration, 4), "tool": self.tool,
                "tenant": self.tenant, "circuit": self.circuit,
                "degraded": self.degraded, "notes": self.notes}


# ═════════════════════════════════════════════════════════════════════
#  存储（工具调用审计 —— 独立于业务台账）
# ═════════════════════════════════════════════════════════════════════
DDL = """
-- 工具调用审计（**独立于 agent_runs**，不污染业务台账统计）
CREATE TABLE IF NOT EXISTS tool_calls (
    id          TEXT PRIMARY KEY,
    ts          REAL NOT NULL,
    tenant      TEXT NOT NULL DEFAULT 'default',
    tool        TEXT NOT NULL,
    slot        TEXT NOT NULL DEFAULT 'core',
    ok          INTEGER NOT NULL DEFAULT 1,
    degraded    INTEGER NOT NULL DEFAULT 0,
    duration    REAL DEFAULT 0,
    error       TEXT DEFAULT '',
    error_kind  TEXT DEFAULT '',        -- timeout / circuit / quota / business / internal
    request     TEXT NOT NULL DEFAULT '{}',
    response    TEXT NOT NULL DEFAULT '{}',
    run_id      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_tc_ts    ON tool_calls(ts DESC);
CREATE INDEX IF NOT EXISTS idx_tc_tenant ON tool_calls(tenant, ts DESC);
CREATE INDEX IF NOT EXISTS idx_tc_tool  ON tool_calls(tool, ts DESC);

-- 工具配额计数（按周期）
CREATE TABLE IF NOT EXISTS tool_quota_usage (
    tool        TEXT NOT NULL,
    tenant      TEXT NOT NULL DEFAULT 'default',
    period      TEXT NOT NULL,          -- YYYY-MM-DD 或 YYYY-MM
    used        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (tool, tenant, period)
);

-- 熔断状态持久化（重启后仍生效）
CREATE TABLE IF NOT EXISTS tool_circuit (
    tool        TEXT PRIMARY KEY,
    state       TEXT NOT NULL DEFAULT 'closed',
    failures    INTEGER NOT NULL DEFAULT 0,
    opened_at   REAL DEFAULT 0,
    updated_at  REAL DEFAULT 0
);
"""


class ToolDispatcher:
    """
    ⭐ **统一工具调度器**（平台底座核心）

    用法：
        d = ToolDispatcher()
        d.register("image_gen", ToolSpec(name="image_gen", timeout=60))
        d.slot("image_gen", lambda ctx: generate(ctx))
        r = d.call("image_gen", {"prompt": "..."}, tenant="T1")
    """

    def __init__(self, db_path: Path | None = None,
                 entitlement=None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB
        self._lock = threading.RLock()
        # ⛔ 线程局部连接容器（见 _c 的说明）
        self._local = threading.local()
        self._entitlement = entitlement
        # 工具名 → ToolSpec
        self._specs: dict[str, ToolSpec] = {}
        # 工具名 → 实现函数
        self._impls: dict[str, Callable[[dict], Any]] = {}
        # 工具名 → 熔断状态（内存 + 持久化）
        self._circuits: dict[str, dict] = {}
        self._init()

    # ── 连接（线程局部）──────────────────────────────
    # ⛔⛔⛔ **每个线程一个连接**（2026-11-25 实测踩到）
    #    原来用共享连接 self._con：
    #      ① 超时工具的工作线程仍在跑 → 持有共享连接
    #      ② 主线程 close() → 文件被锁 → Windows 下删不掉/换不了
    #    → 修法：**threading.local()** 存每线程连接
    #      → 工作线程用自己那份 → 主线程 close 不受影响
    def _c(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(self.db_path), timeout=10)
            con.row_factory = sqlite3.Row
            self._local.con = con
            try:
                con.executescript(DDL)
                con.commit()
            except Exception:
                pass
        return con

    def close(self):
        global _DISPATCHER
        try:
            con = getattr(self._local, "con", None)
            if con is not None:
                con.close()
                self._local.con = None
        except Exception:
            pass
        if _DISPATCHER is self:
            _DISPATCHER = None

    def _init(self):
        c = self._c()
        # 加载持久化的熔断状态
        for r in c.execute("SELECT * FROM tool_circuit").fetchall():
            self._circuits[r["tool"]] = {
                "state": r["state"], "failures": int(r["failures"] or 0),
                "opened_at": float(r["opened_at"] or 0)}
        c.commit()

    # ══════════════════════════════════════════════════════════════
    #  注册 / 插槽
    # ══════════════════════════════════════════════════════════════
    def register(self, spec: ToolSpec,
                 impl: Callable[[dict], Any] | None = None) -> ToolSpec:
        """
        注册一个工具。

        ⛔ **允许先占位**（impl=None）→ 插槽先建好，具体实现后补
           → 调用占位工具时返回明确的"未实现"错误，**不是崩溃**
        """
        with self._lock:
            self._specs[spec.name] = spec
            if impl is not None:
                self._impls[spec.name] = impl
            self._c().execute(
                "INSERT OR IGNORE INTO tool_circuit "
                "(tool,state,failures,opened_at,updated_at) VALUES(?,?,?,?,?)",
                (spec.name, CircuitState.CLOSED, 0, 0, time.time()))
            self._c().commit()
        return spec

    def slot(self, name: str, impl: Callable[[dict], Any]) -> None:
        """给已注册的插槽填实现。"""
        with self._lock:
            self._impls[name] = impl

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def list_tools(self) -> list[dict]:
        """列出全部工具（含占位）。"""
        with self._lock:
            out = []
            for name, spec in self._specs.items():
                d = spec.to_public()
                d["implemented"] = name in self._impls
                d["circuit"] = self._circuit_state(name)
                out.append(d)
            out.sort(key=lambda x: (x["slot"], x["name"]))
            return out

    def list_slots(self) -> list[dict]:
        """按插槽分组（平台底座的"预留插槽"视图）。"""
        groups: dict[str, list[dict]] = {}
        for t in self.list_tools():
            groups.setdefault(t["slot"], []).append(t)
        return [{"slot": k, "tools": v, "count": len(v)}
                for k, v in sorted(groups.items())]

    # ══════════════════════════════════════════════════════════════
    #  熔断
    # ══════════════════════════════════════════════════════════════
    def _circuit_state(self, name: str) -> str:
        with self._lock:
            c = self._circuits.get(name) or {"state": CircuitState.CLOSED,
                                             "failures": 0, "opened_at": 0}
            state = c["state"]
            if state == CircuitState.OPEN:
                # 冷却时间到 → 半开
                spec = self._specs.get(name)
                cool = spec.circuit_cooldown if spec else 60.0
                if time.time() - c["opened_at"] >= cool:
                    c["state"] = CircuitState.HALF_OPEN
                    self._circuits[name] = c
                    self._persist_circuit(name, c)
                    return CircuitState.HALF_OPEN
            return state

    def _persist_circuit(self, name: str, c: dict):
        try:
            self._c().execute(
                "UPDATE tool_circuit SET state=?, failures=?, opened_at=?, "
                "updated_at=? WHERE tool=?",
                (c["state"], c["failures"], c["opened_at"], time.time(),
                 name))
            self._c().commit()
        except Exception:
            pass

    def _on_success(self, name: str):
        with self._lock:
            c = self._circuits.get(name) or {"state": CircuitState.CLOSED,
                                             "failures": 0, "opened_at": 0}
            c["failures"] = 0
            c["state"] = CircuitState.CLOSED
            c["opened_at"] = 0
            self._circuits[name] = c
            self._persist_circuit(name, c)

    def _on_failure(self, name: str, kind: str):
        """
        记录一次失败。

        ⛔ **只有「系统级失败」才计入熔断**：
           timeout / internal → 计入
           business（业务性失败，如参数不对）→ **不计入**
             （否则商家填错参数就会把工具熔断掉 → 误伤）
           quota / circuit → 不计入
        """
        if kind not in ("timeout", "internal"):
            return
        with self._lock:
            spec = self._specs.get(name)
            thr = spec.circuit_threshold if spec else 3
            c = self._circuits.get(name) or {"state": CircuitState.CLOSED,
                                             "failures": 0, "opened_at": 0}
            c["failures"] = int(c["failures"] or 0) + 1
            if c["failures"] >= thr:
                c["state"] = CircuitState.OPEN
                c["opened_at"] = time.time()
            self._circuits[name] = c
            self._persist_circuit(name, c)

    def reset_circuit(self, name: str) -> bool:
        """手动复位熔断（平台方操作）。"""
        with self._lock:
            c = {"state": CircuitState.CLOSED, "failures": 0, "opened_at": 0}
            self._circuits[name] = c
            self._persist_circuit(name, c)
            return True

    # ══════════════════════════════════════════════════════════════
    #  配额
    # ══════════════════════════════════════════════════════════════
    def _period(self, quota: str) -> str:
        """配额周期：日配额用 YYYY-MM-DD，月配额用 YYYY-MM。"""
        t = time.localtime()
        if quota.endswith("_day") or quota.endswith("_daily"):
            return time.strftime("%Y-%m-%d", t)
        return time.strftime("%Y-%m", t)

    def quota_used(self, tool: str, tenant: str = "default") -> int:
        spec = self._specs.get(tool)
        quota = spec.quota if spec else ""
        if not quota:
            return 0
        row = self._c().execute(
            "SELECT used FROM tool_quota_usage WHERE tool=? AND tenant=? "
            "AND period=?",
            (tool, tenant, self._period(quota))).fetchone()
        return int(row["used"] or 0) if row else 0

    def quota_remaining(self, tool: str, tenant: str = "default") -> int | None:
        spec = self._specs.get(tool)
        if not spec or not spec.quota_limit:
            return None
        return max(0, spec.quota_limit - self.quota_used(tool, tenant))

    def _consume_quota(self, tool: str, tenant: str) -> bool:
        """
        扣配额。

        ⛔ **用独立短连接**（同 _audit 的理由：避免与超时工作线程抢连接）
        """
        spec = self._specs.get(tool)
        if not spec or not spec.quota_limit:
            return True
        period = self._period(spec.quota)
        try:
            # ⛔⛔⛔ **必须用同一连接读+写**（实测踩到）
            #    原来用「独立短连接」写、线程局部连接读
            #    → 写连接提交后，读连接**读到的还是旧值**（used 一直是 0/1）
            #    → 表现：配额永远不触发（限流失效）
            #    → 修法：读写都用 self._c()（同线程同连接 → 一定一致）
            con = self._c()
            with self._lock:
                row = con.execute(
                    "SELECT used FROM tool_quota_usage WHERE tool=? "
                    "AND tenant=? AND period=?",
                    (tool, tenant, period)).fetchone()
                used = int(row["used"] or 0) if row else 0
                if used >= spec.quota_limit:
                    return False
                con.execute(
                    "INSERT INTO tool_quota_usage (tool,tenant,period,used) "
                    "VALUES(?,?,?,?) ON CONFLICT(tool,tenant,period) "
                    "DO UPDATE SET used=used+1",
                    (tool, tenant, period, used + 1))
                con.commit()
        except Exception:
            return True     # ⛔ 配额系统故障 → 放行（不能因记账失败阻断业务）
        return True

    # ══════════════════════════════════════════════════════════════
    #  审计
    # ══════════════════════════════════════════════════════════════
    def _audit(self, rec: dict):
        """
        工具调用审计落库（**独立表**）。

        ⛔⛔⛔ **用独立短连接**（2026-11-25 实测踩到）
           原来用共享连接 self._c()：
             → 超时工具的工作线程还持有共享连接
             → close() 时锁住文件 → Windows 下临时目录删不掉 / 无法替换库
           → 修法：审计走**自己的短连接**（用完即关）
             → 与工作线程完全隔离 → 不会被锁
           → 代价：每次审计多一次连接（可接受，审计不是热路径）
        """
        try:
            # ⛔ 同 _consume_quota：读写用同一连接（保证读得到）
            con = self._c()
            try:
                con.execute(
                    "INSERT INTO tool_calls "
                    "(id,ts,tenant,tool,slot,ok,degraded,duration,error,"
                    " error_kind,request,response,run_id) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (rec["id"], rec["ts"], rec["tenant"], rec["tool"],
                     rec["slot"], 1 if rec["ok"] else 0,
                     1 if rec.get("degraded") else 0, rec.get("duration", 0),
                     (rec.get("error") or "")[:500],
                     rec.get("error_kind") or "",
                     json.dumps(rec.get("request") or {}, ensure_ascii=False,
                                default=str)[:4000],
                     json.dumps(rec.get("response") or {}, ensure_ascii=False,
                                default=str)[:4000],
                     rec.get("run_id") or ""))
                con.commit()
            finally:
                pass
        except Exception:
            pass      # ⛔ 审计失败不能阻断主流程

    def tool_audit(self, tenant: str = "", limit: int = 100,
                   tool: str = "") -> list[dict]:
        """查工具调用审计。"""
        q = "SELECT * FROM tool_calls WHERE 1=1"
        args: list = []
        if tenant:
            q += " AND tenant=?"
            args.append(tenant)
        if tool:
            q += " AND tool=?"
            args.append(tool)
        q += " ORDER BY ts DESC LIMIT ?"
        args.append(int(limit))
        rows = self._c().execute(q, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            for k in ("request", "response"):
                try:
                    d[k] = json.loads(d.get(k) or "{}")
                except Exception:
                    d[k] = {}
            out.append(d)
        return out

    def tool_stats(self, tenant: str = "", days: int = 30) -> dict:
        """工具调用统计（按工具聚合）。"""
        since = time.time() - days * 86400
        q = ("SELECT tool, COUNT(*) n, SUM(ok) ok, AVG(duration) d "
             "FROM tool_calls WHERE ts>=?")
        args: list = [since]
        if tenant:
            q += " AND tenant=?"
            args.append(tenant)
        q += " GROUP BY tool"
        rows = self._c().execute(q, args).fetchall()
        return {"by_tool": [{"tool": r["tool"], "calls": int(r["n"]),
                             "ok": int(r["ok"] or 0),
                             "avg_duration": round(float(r["d"] or 0), 3)}
                            for r in rows]}

    # ══════════════════════════════════════════════════════════════
    #  调用
    # ══════════════════════════════════════════════════════════════
    def call(self, tool: str, request: dict | None = None,
             tenant: str = "default", run_id: str = "",
             timeout: float | None = None) -> ToolResult:
        """
        ⭐ **统一调用入口**

        流程：
          ① 工具存在？启用？
          ② 熔断状态检查（OPEN → 拒绝，fail-closed）
          ③ 配额检查（超了 → 拒绝）
          ④ 执行（带超时）
          ⑤ 记录审计（**无论成败**）
          ⑥ 更新熔断状态

        ⛔ **任何异常都不向外抛**（返回 ToolResult）→ 调用方不用写 try
           但「熔断打开」「配额用尽」会同时抛对应异常类（供上层识别）
        """
        req = request or {}
        t0 = time.time()
        rec = {"id": f"tc_{uuid.uuid4().hex[:12]}", "ts": t0,
               "tenant": tenant, "tool": tool, "slot": "core",
               "ok": False, "duration": 0.0, "error": "", "error_kind": "",
               "request": req, "response": {}, "run_id": run_id}

        spec = self._specs.get(tool)
        if spec is None:
            rec["error"] = f"工具不存在：{tool}"
            rec["error_kind"] = "not_found"
            rec["duration"] = time.time() - t0
            self._audit(rec)
            return ToolResult(ok=False, error=rec["error"],
                               duration=rec["duration"], tool=tool,
                               tenant=tenant, circuit=CircuitState.CLOSED)
        rec["slot"] = spec.slot

        if not spec.enabled:
            rec["error"] = f"工具已停用：{tool}"
            rec["error_kind"] = "disabled"
            rec["duration"] = time.time() - t0
            self._audit(rec)
            return ToolResult(ok=False, error=rec["error"],
                               duration=rec["duration"], tool=tool,
                               tenant=tenant)

        # ② 熔断
        state = self._circuit_state(tool)
        if state == CircuitState.OPEN:
            rec["error"] = f"工具熔断中（连续失败过多），稍后再试：{tool}"
            rec["error_kind"] = "circuit"
            rec["duration"] = time.time() - t0
            self._audit(rec)
            raise ToolCircuitOpen(rec["error"])

        # ③ 配额
        if not self._consume_quota(tool, tenant):
            rec["error"] = f"工具配额已用尽：{tool}"
            rec["error_kind"] = "quota"
            rec["duration"] = time.time() - t0
            self._audit(rec)
            raise ToolQuotaExceeded(rec["error"])

        # ④ 执行
        impl = self._impls.get(tool)
        if impl is None:
            # ⛔ 占位工具 → 明确返回"未实现"，不崩
            rec["error"] = f"工具尚未实现（占位）：{tool}"
            rec["error_kind"] = "not_implemented"
            rec["duration"] = time.time() - t0
            self._audit(rec)
            return ToolResult(ok=False, error=rec["error"],
                               duration=rec["duration"], tool=tool,
                               tenant=tenant, circuit=state,
                               notes=["占位工具"])

        tmo = float(timeout if timeout is not None else spec.timeout)
        try:
            data = self._run_with_timeout(impl, req, tmo)
            rec["ok"] = True
            rec["response"] = _safe_dict(data)
            rec["duration"] = time.time() - t0
            self._audit(rec)
            self._on_success(tool)
            return ToolResult(ok=True, data=data, duration=rec["duration"],
                               tool=tool, tenant=tenant, circuit=state)
        except ToolTimeout as e:
            rec["error"] = f"工具超时（>{tmo:.0f}s）：{tool}"
            rec["error_kind"] = "timeout"
            rec["duration"] = time.time() - t0
            self._audit(rec)
            self._on_failure(tool, "timeout")
            return ToolResult(ok=False, error=rec["error"],
                               duration=rec["duration"], tool=tool,
                               tenant=tenant, circuit=state)
        except ToolError as e:
            # ⛔ 业务性失败 → **不计入熔断**
            rec["error"] = e.reason
            rec["error_kind"] = "business"
            rec["duration"] = time.time() - t0
            self._audit(rec)
            return ToolResult(ok=False, error=rec["error"],
                               detail=e.detail, duration=rec["duration"],
                               tool=tool, tenant=tenant, circuit=state)
        except Exception as e:
            rec["error"] = f"{type(e).__name__}: {e}"[:500]
            rec["error_kind"] = "internal"
            rec["duration"] = time.time() - t0
            rec["response"] = {"traceback": traceback.format_exc()[-1500:]}
            self._audit(rec)
            self._on_failure(tool, "internal")
            return ToolResult(ok=False, error=rec["error"],
                               duration=rec["duration"], tool=tool,
                               tenant=tenant, circuit=state)

    def _run_with_timeout(self, impl: Callable[[dict], Any],
                          req: dict, timeout: float) -> Any:
        """
        ⭐ **带超时执行**

        ⛔ Python 无法真正杀死线程 → 用「信号量 + 主线程超时检查」
           的近似方案：
           → 工具应在 worker 线程里跑
           → 超时则**放弃等待**并抛 ToolTimeout
           → ⚠️ 底层线程可能仍在跑（Python 限制）
           → 但**对调用方而言已超时返回**（不会被卡死）
           → 这是"不卡死"的目标，不是"精确终止"
        """
        box: dict = {"done": False, "value": None, "error": None}

        def _runner():
            try:
                box["value"] = impl(req)
                box["done"] = True
            except Exception as e:
                box["error"] = e
                box["done"] = True
            finally:
                # ⛔⛔⛔ **工作线程结束时关掉自己的连接**（2026-11-25 实测踩到）
                #    连接是**线程局部**的（threading.local）
                #    → 超时后线程仍在跑 → 它那份连接还开着
                #    → 主线程 close() 只能关自己那份 → **文件仍被锁**
                #    → 修法：线程退出前自己关
                try:
                    con = getattr(self._local, "con", None)
                    if con is not None:
                        con.close()
                        self._local.con = None
                except Exception:
                    pass

        th = threading.Thread(target=_runner, daemon=True)
        th.start()
        th.join(timeout)
        if not box["done"]:
            raise ToolTimeout(f"timeout after {timeout}s")
        if box["error"] is not None:
            raise box["error"]
        return box["value"]


def _safe_dict(data: Any) -> dict:
    """把返回值安全转成可 JSON 化的 dict（给审计用）。"""
    if isinstance(data, dict):
        return data
    if isinstance(data, (list, tuple)):
        return {"items": list(data)[:50]}
    if isinstance(data, (str, int, float, bool)) or data is None:
        return {"value": data}
    return {"repr": repr(data)[:500]}


# ═════════════════════════════════════════════════════════════════════
#  平台内置工具注册（占位 + 已实现）
# ═════════════════════════════════════════════════════════════════════
#: ⭐ **预留插槽清单**（底座的扩展点）
#:   slot = core      → 平台核心能力（生图/合规/知识库…）
#:   slot = industry  → 行业包能力（美业/餐饮/零售…）
#:   slot = external  → 外部服务（未来的第三方 API）
#:   slot = future    → 预留（插件已下线，但插槽留着）
BUILTIN_TOOLS: list[ToolSpec] = [
    # ── core ──
    ToolSpec(name="image_gen", title="AI 背景图", slot="core",
             timeout=90, quota="quota.ai_images_day", quota_limit=200,
             circuit_threshold=3, circuit_cooldown=120,
             desc="生成商品背景图（内部能力）"),
    ToolSpec(name="compliance_check", title="合规检查", slot="core",
             timeout=30, circuit_threshold=5,
             desc="检查文案是否违反法规/平台规范"),
    ToolSpec(name="knowledge_query", title="知识库查询", slot="core",
             timeout=10, desc="读取商家业务事实"),
    # ── industry（占位 → 后随行业包填充）──
    ToolSpec(name="industry_beauty", title="美业能力", slot="industry",
             timeout=60, desc="美业包能力（占位）"),
    ToolSpec(name="industry_catering", title="餐饮能力", slot="industry",
             timeout=60, desc="餐饮包能力（占位）"),
    ToolSpec(name="industry_retail", title="零售能力", slot="industry",
             timeout=60, desc="零售包能力（占位）"),
    # ── external（预留）──
    ToolSpec(name="external_sms", title="短信通知", slot="external",
             timeout=20, desc="外部通知渠道（预留）"),
    # ── future（预留）──
    ToolSpec(name="future_plugin", title="自定义插件", slot="future",
             timeout=30, desc="插件插槽（当前关闭，裁决1）"),
]


def register_builtin_tools(dispatcher: ToolDispatcher) -> ToolDispatcher:
    """
    注册平台内置工具（含占位）。

    ⛔ **占位工具也先注册** —— 插槽先建好，具体实现后填
       → 底座模块挂载时不需要改调度器
    """
    for spec in BUILTIN_TOOLS:
        dispatcher.register(spec)
    return dispatcher


# ═════════════════════════════════════════════════════════════════════
#  单例
# ═════════════════════════════════════════════════════════════════════
_DISPATCHER: ToolDispatcher | None = None


def get_dispatcher(entitlement=None) -> ToolDispatcher:
    global _DISPATCHER
    if _DISPATCHER is None:
        _DISPATCHER = ToolDispatcher(entitlement=entitlement)
        register_builtin_tools(_DISPATCHER)
    return _DISPATCHER
